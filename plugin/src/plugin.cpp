// StrikeLines: a strike-through column for Notepad++
// Copyright (c) 2026 dariusoh
// Released under the MIT License (see LICENSE).
// https://github.com/dariusoh/StrikeLines
//
// A narrow clickable column sits at the left edge of both editor views. Click it
// beside a line to strike that line through; click again to clear it. With
// several lines selected, a click inside the selection toggles them all,
// including separate pieces selected with Ctrl and column selections made with Alt.
//
// Strikes are saved per file in <plugin config>\strikelines.json (the file the
// Python Script version used, so strikes carry over) and come back when the
// file is opened again. Each saved line keeps a hash of its text, so a file
// edited elsewhere still gets its strikes on the matching lines. Tabs that were
// never saved ("new 1") are kept under their tab name.
//
// Everything runs on Notepad++'s own thread: notifications, menu commands and
// the save timer.
#include "npp_api.h"
#include "store.h"
#include "version.h"

#include <bcrypt.h>
#include <intrin.h>
#include <shlwapi.h>
#include <time.h>

#include <algorithm>
#include <cstdint>
#include <cwchar>
#include <exception>
#include <iterator>
#include <set>
#include <unordered_map>
#include <unordered_set>

namespace {

// ---- look and feel -------------------------------------------------------------
const COLORREF STRIKE_COLOUR = RGB(200, 40, 40);  // the line drawn through the text
const int STROKE_WIDTH = 150;                     // its thickness, hundredths of a pixel
const COLORREF GREY_COLOUR = RGB(150, 150, 150);  // struck text
const COLORREF MARK_COLOUR = RGB(200, 40, 40);    // the dash shown in the column
const int MARGIN_FIRST = 4;                       // Notepad++ itself uses columns 0-3
const int MARGIN_MIN_WIDTH = 14;                  // pixels; wider if the margin font is
const UINT SAVE_DELAY_MS = 1000;                  // after the last change, before writing the file
const UINT LOAD_RETRY_MS = 5000;                  // between tries to read a strike file that could not be read
const ULONGLONG CAPTURE_GAP_MS = 50;              // between strike records during fast edits
const Sci_Position INDEX_LIMIT = 200000;          // largest file searched for moved lines
const int FALLBACK_MARKER = 16;                   // only if Notepad++ cannot allocate one
const int FALLBACK_INDICATORS[2] = {9, 10};
const ULONGLONG SCRIPT_CHECK_MS = 3000;
const char UNTITLED[] = "untitled:";

const wchar_t MSG_SCRIPT_INSTALLED[] =
    L"The Python Script version of StrikeLines is also installed, so the StrikeLines plugin "
    L"is off for now (two copies would both write your strikes).\n\n"
    L"To use the plugin: Plugins > Python Script > Scripts > StrikeLines - Uninstall, then "
    L"restart Notepad++. Your strikes are kept: both versions use the same file.";
const wchar_t MSG_SCRIPT_STARTED[] =
    L"The Python Script version of StrikeLines was just started, so the StrikeLines plugin has "
    L"stopped for this session to keep your strikes safe.\n\n"
    L"To use the plugin: Plugins > Python Script > Scripts > StrikeLines - Uninstall, delete the "
    L"StrikeLines files from the Python Script scripts folder, then restart Notepad++.";

struct View {
	HWND hwnd = nullptr;
	SciFnDirect fn = nullptr;
	sptr_t ptr = 0;
	sptr_t Call(unsigned int msg, uptr_t w = 0, sptr_t l = 0) const {
		return fn ? fn(ptr, msg, w, l) : (sptr_t)SendMessageW(hwnd, msg, w, l);
	}
};

struct BufState {
	bool loaded = false;        // saved strikes applied
	bool hasLen = false;
	Sci_Position knownLen = 0;  // length after our last look
	std::string key;            // store key it was last recorded under
	bool dirty = false;         // edited since its last record
	bool cleared = false;       // emptied by an edit (reload, select-all + delete)
	bool reapply = false;       // redraw from the record when next applied (the strike file was read late)
	ULONGLONG lastCapture = 0;
};

NppData g_npp{};
FuncItem g_funcs[3];
View g_view[2];
Store g_store;
std::unordered_map<UINT_PTR, BufState> g_buf;
std::wstring g_configDir;

bool g_ready = false;    // set up and running
bool g_off = false;      // stopped for this session (see g_offReason)
std::wstring g_offReason;
bool g_closing = false;  // Notepad++ is closing its tabs to exit
bool g_pythonScript = false;

int g_marker = FALLBACK_MARKER;
unsigned int g_bit = 0;
int g_ind[2] = {FALLBACK_INDICATORS[0], FALLBACK_INDICATORS[1]};
int g_margin = MARGIN_FIRST;
int g_width[2] = {MARGIN_MIN_WIDTH, MARGIN_MIN_WIDTH};

UINT_PTR g_saveTimer = 0;
UINT_PTR g_loadTimer = 0;
int g_saveFailures = 0;
ULONGLONG g_lastScriptCheck = 0;
std::wstring g_pendingMessage;

BCRYPT_ALG_HANDLE g_md5 = nullptr;
std::vector<UCHAR> g_md5Object;

// ---- Notepad++ ---------------------------------------------------------------
LRESULT Npp(UINT msg, WPARAM w = 0, LPARAM l = 0) { return SendMessageW(g_npp._nppHandle, msg, w, l); }

int ActiveView() { return Npp(NPPM_GETCURRENTVIEW) == 1 ? 1 : 0; }

// The buffer shown in view v, or 0 if the view is hidden.
UINT_PTR BufferOfView(int v) {
	if (v == ActiveView())
		return (UINT_PTR)Npp(NPPM_GETCURRENTBUFFERID);
	LRESULT index = Npp(NPPM_GETCURRENTDOCINDEX, 0, v);
	if (index < 0)
		return 0;
	return (UINT_PTR)Npp(NPPM_GETBUFFERIDFROMPOS, (WPARAM)index, v);
}

int ViewOfHwnd(void *hwnd) {
	if (hwnd == g_npp._scintillaMainHandle)
		return 0;
	if (hwnd == g_npp._scintillaSecondHandle)
		return 1;
	return -1;
}

// A view showing buffer bid (the active one first), or -1.
int ViewShowing(UINT_PTR bid) {
	if (!bid)
		return -1;
	int a = ActiveView();
	if (BufferOfView(a) == bid)
		return a;
	if (BufferOfView(1 - a) == bid)
		return 1 - a;
	return -1;
}

View MakeView(HWND hwnd) {
	View v;
	v.hwnd = hwnd;
	v.fn = (SciFnDirect)SendMessageW(hwnd, SCI_GETDIRECTFUNCTION, 0, 0);
	v.ptr = (sptr_t)SendMessageW(hwnd, SCI_GETDIRECTPOINTER, 0, 0);
	return v;
}

void CALLBACK MessageTimerProc(HWND, UINT, UINT_PTR id, DWORD) {
	KillTimer(nullptr, id);
	std::wstring text;
	text.swap(g_pendingMessage);
	if (!text.empty())
		MessageBoxW(g_npp._nppHandle, text.c_str(), L"StrikeLines", MB_OK | MB_ICONINFORMATION);
}

// A message box once Notepad++ has finished what it is doing.
void ShowLater(const std::wstring &text) {
	g_pendingMessage = text;
	SetTimer(nullptr, 0, 300, MessageTimerProc);
}

// ---- files and keys ------------------------------------------------------------
bool ReadWholeFile(const std::wstring &path, std::string &out, LONGLONG limit) {
	HANDLE h = CreateFileW(path.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
	                       OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (h == INVALID_HANDLE_VALUE)
		return false;
	LARGE_INTEGER size{};
	bool ok = GetFileSizeEx(h, &size) && size.QuadPart <= limit;
	if (ok) {
		out.assign((size_t)size.QuadPart, '\0');
		DWORD got = 0;
		ok = size.QuadPart == 0 || (ReadFile(h, &out[0], (DWORD)out.size(), &got, nullptr) && got == out.size());
	}
	CloseHandle(h);
	return ok;
}

std::wstring BufferPath(UINT_PTR bid) {
	LRESULT n = Npp(NPPM_GETFULLPATHFROMBUFFERID, bid, 0);
	if (n <= 0)
		return std::wstring();
	std::wstring s((size_t)n + 1, L'\0');
	if (Npp(NPPM_GETFULLPATHFROMBUFFERID, bid, (LPARAM)&s[0]) <= 0)
		return std::wstring();
	s.resize(wcslen(s.c_str()));
	return s;
}

// Python 2.7 os.path.isabs on Windows (the Python Script version's rule).
bool IsAbsLikePython(const std::wstring &p) {
	std::wstring rest = p;
	if (p.size() > 1) {
		std::wstring n = p;
		std::replace(n.begin(), n.end(), L'/', L'\\');
		if (n.compare(0, 2, L"\\\\") == 0 && (n.size() < 3 || n[2] != L'\\')) {  // UNC
			size_t i = n.find(L'\\', 2);
			if (i != std::wstring::npos) {
				size_t j = n.find(L'\\', i + 1);
				if (j != i + 1) {
					if (j == std::wstring::npos)
						j = p.size();
					rest = p.substr(j);
				}
			}
		} else if (n[1] == L':') {
			rest = p.substr(2);
		}
	}
	return !rest.empty() && (rest[0] == L'/' || rest[0] == L'\\');
}

// os.path.normcase(os.path.abspath(p)): full path, back slashes, lower case.
std::wstring NormPath(const std::wstring &p) {
	std::wstring full = p;
	DWORD n = GetFullPathNameW(p.c_str(), 0, nullptr, nullptr);
	if (n) {
		std::wstring buf(n, L'\0');
		DWORD got = GetFullPathNameW(p.c_str(), n, &buf[0], nullptr);
		if (got && got < n) {
			buf.resize(got);
			full = buf;
		}
	}
	std::replace(full.begin(), full.end(), L'/', L'\\');
	if (!full.empty()) {
		int len = LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, full.c_str(), (int)full.size(), nullptr, 0,
		                        nullptr, nullptr, 0);
		if (len > 0) {
			std::wstring low((size_t)len, L'\0');
			LCMapStringEx(LOCALE_NAME_INVARIANT, LCMAP_LOWERCASE, full.c_str(), (int)full.size(), &low[0], len, nullptr,
			              nullptr, 0);
			full = low;
		}
	}
	return full;
}

// Store key for a buffer: its normalised full path, or for a tab that was never
// saved, "untitled:" plus its tab name ("untitled:new 1").
std::string KeyFor(UINT_PTR bid) {
	std::wstring path = BufferPath(bid);
	if (path.empty())
		return std::string();
	if (!IsAbsLikePython(path))
		return UNTITLED + ToUtf8(path);
	return ToUtf8(NormPath(path));
}

bool IsUntitled(const std::string &key) { return key.compare(0, sizeof(UNTITLED) - 1, UNTITLED) == 0; }

// ---- line hashes (first 12 hex digits of MD5 of the line without its line end)
bool OpenMd5() {
	if (BCryptOpenAlgorithmProvider(&g_md5, BCRYPT_MD5_ALGORITHM, nullptr, 0) != 0) {
		g_md5 = nullptr;
		return false;
	}
	DWORD size = 0, got = 0;
	if (BCryptGetProperty(g_md5, BCRYPT_OBJECT_LENGTH, (PUCHAR)&size, sizeof size, &got, 0) != 0) {
		BCryptCloseAlgorithmProvider(g_md5, 0);
		g_md5 = nullptr;
		return false;
	}
	g_md5Object.assign(size, 0);
	return true;
}

// 48-bit value of the first 6 bytes; ~0 if hashing failed.
uint64_t Md5Head(const char *data, size_t len) {
	BCRYPT_HASH_HANDLE h = nullptr;
	UCHAR digest[16];
	if (BCryptCreateHash(g_md5, &h, g_md5Object.data(), (ULONG)g_md5Object.size(), nullptr, 0, 0) != 0)
		return ~0ULL;
	bool ok = BCryptHashData(h, (PUCHAR)data, (ULONG)len, 0) == 0 && BCryptFinishHash(h, digest, 16, 0) == 0;
	BCryptDestroyHash(h);
	if (!ok)
		return ~0ULL;
	uint64_t v = 0;
	for (int k = 0; k < 6; ++k)
		v = (v << 8) | digest[k];
	return v;
}

std::string Hex12(uint64_t v) {
	char buf[24];  // 16 digits when v is the failure value ~0
	sprintf_s(buf, "%012llx", (unsigned long long)v);
	return buf;
}

uint64_t ParseHex12(const std::string &s) {
	if (s.size() != 12)
		return ~1ULL;  // never equal to a line's hash
	uint64_t v = 0;
	for (char c : s) {
		v <<= 4;
		if (c >= '0' && c <= '9')
			v |= (uint64_t)(c - '0');
		else if (c >= 'a' && c <= 'f')
			v |= (uint64_t)(c - 'a' + 10);
		else
			return ~1ULL;
	}
	return v;
}

const uint64_t EMPTY_HASH = 0xd41d8cd98f00ULL;  // MD5 of nothing

uint64_t LineHash(const View &view, Sci_Position line, Sci_Position count) {
	Sci_Position s = view.Call(SCI_POSITIONFROMLINE, line);
	Sci_Position e = line + 1 < count ? view.Call(SCI_POSITIONFROMLINE, line + 1) : view.Call(SCI_GETLENGTH);
	const char *p = "";
	size_t n = 0;
	if (e > s) {
		p = (const char *)view.Call(SCI_GETRANGEPOINTER, s, e - s);
		n = p ? (size_t)(e - s) : 0;
		if (!p)
			p = "";
	}
	while (n && (p[n - 1] == '\r' || p[n - 1] == '\n'))
		--n;
	return Md5Head(p, n);
}

// ---- the column --------------------------------------------------------------
bool MarginFree(const View &v, int m) {
	return m < v.Call(SCI_GETMARGINS) && v.Call(SCI_GETMARGINWIDTHN, m) == 0 && v.Call(SCI_GETMARGINMASKN, m) == 0 &&
	       !v.Call(SCI_GETMARGINSENSITIVEN, m);
}

// The first column from MARGIN_FIRST on that is free in both views (another
// plugin may already use one); a new column after the last if none is.
int ChooseMargin() {
	int count = (int)std::max(g_view[0].Call(SCI_GETMARGINS), g_view[1].Call(SCI_GETMARGINS));
	for (int m = MARGIN_FIRST; m < count; ++m)
		if (MarginFree(g_view[0], m) && MarginFree(g_view[1], m))
			return m;
	return std::max(count, MARGIN_FIRST);
}

int MarginWidth(const View &v) {
	return std::max(MARGIN_MIN_WIDTH, (int)v.Call(SCI_TEXTWIDTH, STYLE_LINENUMBER, (sptr_t) "W") + 6);
}

void SetupView(int i) {
	const View &v = g_view[i];
	if (v.Call(SCI_GETMARGINS) <= g_margin)
		v.Call(SCI_SETMARGINS, g_margin + 1);
	if (v.Call(SCI_GETMARGINTYPEN, 1) == SC_MARGIN_COLOUR) {  // match the bookmark column
		v.Call(SCI_SETMARGINTYPEN, g_margin, SC_MARGIN_COLOUR);
		v.Call(SCI_SETMARGINBACKN, g_margin, v.Call(SCI_GETMARGINBACKN, 1));
	} else {
		v.Call(SCI_SETMARGINTYPEN, g_margin, SC_MARGIN_SYMBOL);
	}
	int count = (int)v.Call(SCI_GETMARGINS);
	for (int m = 0; m < count; ++m) {
		if (m == g_margin)
			continue;
		unsigned int mask = (unsigned int)v.Call(SCI_GETMARGINMASKN, m);
		if (mask & g_bit)
			v.Call(SCI_SETMARGINMASKN, m, (sptr_t)(int)(mask & ~g_bit));
	}
	v.Call(SCI_SETMARGINMASKN, g_margin, (sptr_t)(int)g_bit);
	v.Call(SCI_SETMARGINSENSITIVEN, g_margin, 1);
	v.Call(SCI_SETMARGINWIDTHN, g_margin, g_width[i]);
	v.Call(SCI_MARKERDEFINE, g_marker, SC_MARK_MINUS);
	v.Call(SCI_MARKERSETFORE, g_marker, MARK_COLOUR);
	v.Call(SCI_MARKERSETBACK, g_marker, MARK_COLOUR);
	v.Call(SCI_INDICSETSTYLE, g_ind[0], INDIC_STRIKE);
	v.Call(SCI_INDICSETFORE, g_ind[0], STRIKE_COLOUR);
	v.Call(SCI_INDICSETUNDER, g_ind[0], 0);
	v.Call(SCI_INDICSETSTROKEWIDTH, g_ind[0], STROKE_WIDTH);
	v.Call(SCI_INDICSETSTYLE, g_ind[1], INDIC_TEXTFORE);
	v.Call(SCI_INDICSETFORE, g_ind[1], GREY_COLOUR);
}

bool ViewNeedsSetup(int i) {
	const View &v = g_view[i];
	return v.Call(SCI_GETMARGINWIDTHN, g_margin) != g_width[i] ||
	       (unsigned int)v.Call(SCI_GETMARGINMASKN, g_margin) != g_bit ||
	       ((unsigned int)v.Call(SCI_GETMARGINMASKN, 1) & g_bit) != 0;
}

// The Python Script version's column: another clickable column from 4 on whose
// only marker is a dash.
bool ScriptColumnIn(const View &v) {
	int count = (int)v.Call(SCI_GETMARGINS);
	for (int m = MARGIN_FIRST; m < count; ++m) {
		if (m == g_margin || !v.Call(SCI_GETMARGINSENSITIVEN, m) || v.Call(SCI_GETMARGINWIDTHN, m) <= 0)
			continue;
		unsigned long mask = (unsigned long)(unsigned int)v.Call(SCI_GETMARGINMASKN, m);
		if (!mask || (mask & (mask - 1)))
			continue;
		unsigned long marker = 0;
		_BitScanForward(&marker, mask);
		if (v.Call(SCI_MARKERSYMBOLDEFINED, marker) == SC_MARK_MINUS)
			return true;
	}
	return false;
}

// Make the strike drawing on lines l0..l1 match their markers.
void SyncRange(const View &view, Sci_Position l0, Sci_Position l1) {
	Sci_Position count = view.Call(SCI_GETLINECOUNT);
	l0 = std::max<Sci_Position>(0, std::min(l0, count - 1));
	l1 = std::max(l0, std::min(l1, count - 1));
	Sci_Position start = view.Call(SCI_POSITIONFROMLINE, l0);
	Sci_Position end = l1 + 1 < count ? view.Call(SCI_POSITIONFROMLINE, l1 + 1) : view.Call(SCI_GETLENGTH);
	std::vector<std::pair<Sci_Position, Sci_Position>> spans;
	for (Sci_Position ln = view.Call(SCI_MARKERNEXT, l0, g_bit); ln != -1 && ln <= l1;
	     ln = view.Call(SCI_MARKERNEXT, ln + 1, g_bit)) {
		Sci_Position s = view.Call(SCI_GETLINEINDENTPOSITION, ln);  // leave the indent unstruck
		Sci_Position e = view.Call(SCI_GETLINEENDPOSITION, ln);
		if (e > s)
			spans.emplace_back(s, e - s);
	}
	sptr_t was = view.Call(SCI_GETINDICATORCURRENT);
	for (int ind : g_ind) {
		view.Call(SCI_SETINDICATORCURRENT, ind);
		if (end > start)
			view.Call(SCI_INDICATORCLEARRANGE, start, end - start);
		for (const auto &sp : spans)
			view.Call(SCI_INDICATORFILLRANGE, sp.first, sp.second);
	}
	view.Call(SCI_SETINDICATORCURRENT, was);
}

bool IsStruck(const View &view, Sci_Position line) {
	return ((unsigned int)view.Call(SCI_MARKERGET, line) & g_bit) != 0;
}

void SetLines(const View &view, const std::vector<Sci_Position> &lines, bool strike) {
	if (lines.empty())
		return;
	for (Sci_Position ln : lines) {
		if (strike) {
			if (!IsStruck(view, ln))
				view.Call(SCI_MARKERADD, ln, g_marker);
		} else {
			for (int guard = 0; guard < 64 && IsStruck(view, ln); ++guard)
				view.Call(SCI_MARKERDELETE, ln, g_marker);
		}
	}
	auto mm = std::minmax_element(lines.begin(), lines.end());
	SyncRange(view, *mm.first, *mm.second);
}

std::vector<StrikeLine> StruckLines(const View &view) {
	std::vector<StrikeLine> out;
	Sci_Position count = view.Call(SCI_GETLINECOUNT);
	for (Sci_Position ln = view.Call(SCI_MARKERNEXT, 0, g_bit); ln != -1; ln = view.Call(SCI_MARKERNEXT, ln + 1, g_bit))
		out.push_back({(long long)ln, Hex12(LineHash(view, ln, count))});
	return out;
}

// Every line a selection touches, sorted. Ctrl+drag, Ctrl+click and Alt+drag make
// several selections, and each one counts, not only the main one.
std::vector<Sci_Position> SelectedLines(const View &v) {
	std::vector<Sci_Position> out;
	Sci_Position n = std::max<Sci_Position>(v.Call(SCI_GETSELECTIONS), 1);
	for (Sci_Position k = 0; k < n; ++k) {
		Sci_Position s = v.Call(SCI_GETSELECTIONNSTART, k), e = v.Call(SCI_GETSELECTIONNEND, k);
		Sci_Position a = v.Call(SCI_LINEFROMPOSITION, s), b = v.Call(SCI_LINEFROMPOSITION, e);
		if (b > a && e == v.Call(SCI_POSITIONFROMLINE, b))
			--b;  // a selection ending at column 0 stops a line early
		for (Sci_Position l = a; l <= b; ++l)
			out.push_back(l);
	}
	std::sort(out.begin(), out.end());
	out.erase(std::unique(out.begin(), out.end()), out.end());
	return out;
}

// ---- saving ------------------------------------------------------------------
void WriteNow(bool final = false);
bool TryLateLoad();

void StopSaveTimer() {
	if (g_saveTimer) {
		KillTimer(nullptr, g_saveTimer);
		g_saveTimer = 0;
	}
}

void CALLBACK SaveTimerProc(HWND, UINT, UINT_PTR, DWORD) {
	StopSaveTimer();
	WriteNow();
}

void ScheduleSave(UINT delayMs) {
	StopSaveTimer();
	g_saveTimer = SetTimer(nullptr, 0, delayMs, SaveTimerProc);
}

void WriteNow(bool final) {
	StopSaveTimer();
	if (!g_store.Pending())
		return;
	if (!g_store.Loaded())
		TryLateLoad();
	Store::WriteResult r = g_store.Write(final);
	if (r == Store::WriteResult::Written || r == Store::WriteResult::Nothing) {
		g_saveFailures = 0;
		return;
	}
	++g_saveFailures;
	if (!final)  // try again later, waiting longer each time (up to a minute)
		ScheduleSave((UINT)std::min(60000, 1000 << std::min(g_saveFailures, 6)));
}

// Record the strikes of buffer bid in memory (the file is written later). Only
// while bid is shown in a view. When the buffer's name changed (saved under a
// new name, renamed), its record moves to the new name. True if it changed.
bool Capture(UINT_PTR bid) {
	if (g_closing || !bid)
		return false;
	int v = ViewShowing(bid);
	if (v < 0)
		return false;
	BufState &bs = g_buf[bid];
	if (bs.cleared)
		return false;  // mid-reload: the record must survive until reapplied
	bs.dirty = false;
	bs.lastCapture = GetTickCount64();
	std::string key = KeyFor(bid);
	if (key.empty())
		return false;
	std::vector<StrikeLine> lines = StruckLines(g_view[v]);
	std::string oldKey = bs.key;
	bs.key = key;
	bool changed = false;
	if (!oldKey.empty() && oldKey != key && g_store.Remove(oldKey))
		changed = true;
	if (g_store.Put(key, lines, (long long)_time64(nullptr)))
		changed = true;
	return changed;
}

void CaptureAndSave(UINT_PTR bid, bool now = false) {
	if (Capture(bid)) {
		if (now)
			WriteNow();
		else
			ScheduleSave(SAVE_DELAY_MS);
	}
}

bool HasRecord(UINT_PTR bid) {
	auto it = g_buf.find(bid);
	std::string key = (it != g_buf.end() && !it->second.key.empty()) ? it->second.key : KeyFor(bid);
	return !key.empty() && g_store.HasLines(key);
}

// Put back the saved strikes of buffer bid (shown in view v).
void ApplySaved(int v, UINT_PTR bid) {
	const View &view = g_view[v];
	BufState &bs = g_buf[bid];
	bs.loaded = true;
	bool reapply = bs.reapply;
	bs.reapply = false;
	bs.knownLen = view.Call(SCI_GETLENGTH);
	bs.hasLen = true;
	std::string key = KeyFor(bid);
	if (key.empty())
		return;
	bs.key = key;
	Sci_Position count = view.Call(SCI_GETLINECOUNT);
	bool live = view.Call(SCI_MARKERNEXT, 0, g_bit) != -1;
	// The strike file was read late and this tab has strikes made meanwhile. They
	// may have moved since they were recorded, so they stay as they are: only the
	// saved ones are added, on lines not struck already.
	bool add = reapply && live;
	std::vector<StrikeLine> saved;
	if (!(add && g_store.LateLines(key, saved)))
		saved = g_store.Get(key);
	if (saved.empty())
		return;
	if (live && !add) {  // already struck (the other view shows it too)
		SyncRange(view, 0, count - 1);
		return;
	}
	std::unordered_map<Sci_Position, uint64_t> hashes;
	auto lineHash = [&](Sci_Position n) {
		auto it = hashes.find(n);
		if (it == hashes.end())
			it = hashes.emplace(n, LineHash(view, n, count)).first;
		return it->second;
	};
	std::unordered_map<uint64_t, std::set<Sci_Position>> index;  // line text -> lines not struck yet
	bool indexed = false;
	std::unordered_set<Sci_Position> used;
	if (add)
		for (Sci_Position ln = view.Call(SCI_MARKERNEXT, 0, g_bit); ln != -1; ln = view.Call(SCI_MARKERNEXT, ln + 1, g_bit))
			used.insert(ln);
	const std::unordered_set<Sci_Position> struckBefore = used;
	for (const StrikeLine &s : saved) {
		if (s.line >= 0 && s.line < (long long)count && struckBefore.count((Sci_Position)s.line))
			continue;  // struck this session too
		uint64_t want = ParseHex12(s.hash);
		long long target = -1;
		if (s.line >= 0 && s.line < (long long)count && !used.count((Sci_Position)s.line) &&
		    lineHash((Sci_Position)s.line) == want) {
			target = s.line;
		} else if (want != EMPTY_HASH && count <= INDEX_LIMIT) {
			// The line moved (file changed elsewhere): take the nearest line
			// with the same text that is not already struck (the lower one on a tie).
			if (!indexed) {
				for (Sci_Position i = 0; i < count; ++i)
					if (!used.count(i))
						index[lineHash(i)].insert(i);
				indexed = true;
			}
			auto it = index.find(want);
			if (it != index.end() && !it->second.empty()) {
				const std::set<Sci_Position> &free = it->second;
				long long at = std::max<long long>(0, std::min<long long>(s.line, (long long)count));
				auto hi = free.lower_bound((Sci_Position)at);
				if (hi != free.end())
					target = *hi;
				if (hi != free.begin()) {
					long long lo = *std::prev(hi);
					if (target < 0 || s.line - lo <= target - s.line)
						target = lo;
				}
			}
		}
		if (target >= 0) {
			used.insert((Sci_Position)target);
			if (indexed) {
				auto it = index.find(lineHash((Sci_Position)target));
				if (it != index.end())
					it->second.erase((Sci_Position)target);
			}
			view.Call(SCI_MARKERADD, (uptr_t)target, g_marker);
		}
	}
	SyncRange(view, 0, count - 1);
	if (add)
		CaptureAndSave(bid);  // the record follows the screen again
}

void StopLoadTimer() {
	if (g_loadTimer) {
		KillTimer(nullptr, g_loadTimer);
		g_loadTimer = 0;
	}
}

// The strike file could not be read at start. Try again; once it can be read,
// its strikes and this session's are kept together, and the open tabs are
// redrawn from them. True once the file has been read.
bool TryLateLoad() {
	if (g_store.Loaded()) {
		StopLoadTimer();
		return true;
	}
	int a = ActiveView();
	if (!g_closing) {
		for (int v : {a, 1 - a}) {  // what is on screen now goes into the merge
			UINT_PTR bid = BufferOfView(v);
			auto it = g_buf.find(bid);
			if (bid && it != g_buf.end() && it->second.loaded)
				Capture(bid);
		}
	}
	if (!g_store.LateLoad())
		return false;
	StopLoadTimer();
	for (auto &b : g_buf) {
		b.second.loaded = false;
		b.second.reapply = true;
	}
	if (!g_closing && g_ready && !g_off) {
		for (int v : {a, 1 - a}) {
			UINT_PTR bid = BufferOfView(v);
			if (bid && !g_buf[bid].loaded && !g_buf[bid].cleared)
				ApplySaved(v, bid);
		}
		ScheduleSave(SAVE_DELAY_MS);
	}
	return true;
}

void CALLBACK LoadTimerProc(HWND, UINT, UINT_PTR, DWORD) {
	if (g_off || !g_ready || g_closing) {
		StopLoadTimer();
		return;
	}
	try {
		TryLateLoad();
	} catch (...) {
		Log(L"ERROR reading the strike file again");
	}
}

// Strike or clear the given lines of the buffer shown in view v; ref decides which way.
void ToggleLines(int v, UINT_PTR bid, const std::vector<Sci_Position> &lines, Sci_Position ref) {
	if (lines.empty())
		return;
	const View &view = g_view[v];
	BufState &bs = g_buf[bid];
	if (!bs.loaded && !bs.cleared)
		ApplySaved(v, bid);  // never record over strikes not put back yet
	bool strike = !IsStruck(view, ref);
	bs.cleared = false;  // acting on what is on screen now
	SetLines(view, lines, strike);
	bs.knownLen = view.Call(SCI_GETLENGTH);
	bs.hasLen = true;
	CaptureAndSave(bid, true);
}

// ---- session: unsaved tabs that are gone -----------------------------------------
bool IsWordChar(char c) { return isalnum((unsigned char)c) || c == '_' || (unsigned char)c >= 0x80; }

std::string XmlUnescape(std::string s) {
	auto replaceAll = [&](const std::string &from, const std::string &to) {
		for (size_t p = 0; (p = s.find(from, p)) != std::string::npos; p += to.size())
			s.replace(p, from.size(), to);
	};
	replaceAll("&lt;", "<");
	replaceAll("&gt;", ">");
	replaceAll("&quot;", "\"");
	replaceAll("&apos;", "'");
	replaceAll("&amp;", "&");
	return s;
}

// Notepad++'s session.xml: in the -settingsDir folder when one is given, else in
// the folder above plugins\config.
std::wstring SessionFile() {
	std::vector<std::wstring> paths;
	wchar_t buf[1024] = {};
	if (Npp(NPPM_GETNPPSETTINGSDIRPATH, 1023, (LPARAM)buf) > 0 && buf[0])
		paths.push_back(std::wstring(buf) + L"\\session.xml");
	wchar_t up[MAX_PATH * 4] = {};
	wcsncpy_s(up, g_configDir.c_str(), _TRUNCATE);
	if (PathRemoveFileSpecW(up) && PathRemoveFileSpecW(up))
		paths.push_back(std::wstring(up) + L"\\session.xml");
	for (const auto &p : paths) {
		DWORD a = GetFileAttributesW(p.c_str());
		if (a != INVALID_FILE_ATTRIBUTES && !(a & FILE_ATTRIBUTE_DIRECTORY))
			return p;
	}
	return std::wstring();
}

// Tab names in Notepad++'s saved session; false if it can't be read.
bool SessionNames(std::set<std::string> &names) {
	std::wstring path = SessionFile();
	std::string text;
	if (path.empty() || !ReadWholeFile(path, text, 64LL << 20))
		return false;
	const std::string open = "<File", attr = "filename=\"";
	size_t p = 0;
	while ((p = text.find(open, p)) != std::string::npos) {
		size_t after = p + open.size();
		if (after < text.size() && IsWordChar(text[after])) {
			p = after;
			continue;
		}
		size_t end = text.find('>', after);
		if (end == std::string::npos)
			break;
		size_t next = after;
		for (size_t q = text.find(attr, after); q != std::string::npos && q < end; q = text.find(attr, q + 1)) {
			if (IsWordChar(text[q - 1]))
				continue;
			size_t vs = q + attr.size();
			size_t ve = text.find('"', vs);
			if (ve == std::string::npos)
				break;
			names.insert(XmlUnescape(text.substr(vs, ve - vs)));
			next = ve + 1;
			break;
		}
		p = next;
	}
	return true;
}

bool OtherNotepadRunning() {
	struct Find {
		DWORD self;
		bool found;
	} find{GetCurrentProcessId(), false};
	EnumWindows(
	    [](HWND hwnd, LPARAM lp) -> BOOL {
		    auto *f = reinterpret_cast<Find *>(lp);
		    wchar_t cls[64] = {};
		    GetClassNameW(hwnd, cls, 64);
		    if (wcscmp(cls, L"Notepad++") != 0)
			    return TRUE;
		    DWORD pid = 0;
		    GetWindowThreadProcessId(hwnd, &pid);
		    if (pid != f->self) {
			    f->found = true;
			    return FALSE;
		    }
		    return TRUE;
	    },
	    (LPARAM)&find);
	return find.found;
}

// Drop records of unsaved tabs that are neither open nor in the saved session
// (closed without saving in an earlier run). Runs once at start, and only when
// no other Notepad++ is running (its open tabs are not in our session).
void PurgeUntitled() {
	if (OtherNotepadRunning()) {
		Log(L"another Notepad++ is running: unsaved-tab records left as they are");
		return;
	}
	std::set<std::string> session;
	if (!SessionNames(session))
		return;  // can't tell what is stale; keep everything
	std::set<std::string> keep;
	for (const auto &n : session)
		if (!n.empty() && !IsAbsLikePython(FromUtf8(n)))
			keep.insert(UNTITLED + n);
	const int lists[2][2] = {{MAIN_VIEW, PRIMARY_VIEW}, {SUB_VIEW, SECOND_VIEW}};
	for (const auto &l : lists) {
		LRESULT nb = Npp(NPPM_GETNBOPENFILES, 0, l[1]);
		for (LRESULT i = 0; i < nb; ++i) {
			UINT_PTR bid = (UINT_PTR)Npp(NPPM_GETBUFFERIDFROMPOS, (WPARAM)i, l[0]);
			std::string key = bid ? KeyFor(bid) : std::string();
			if (!key.empty())
				keep.insert(key);
		}
	}
	std::wstring dropped;
	int count = 0;
	for (const auto &k : g_store.Keys())
		if (IsUntitled(k) && !keep.count(k) && g_store.Remove(k)) {
			dropped += (count++ ? L", " : L"") + FromUtf8(k);
		}
	if (count) {
		WriteNow();
		Log(L"dropped " + std::to_wstring(count) + L" closed unsaved tab(s): " + dropped);
	}
}

// ---- the Python Script version -------------------------------------------------
// True if Python Script is loaded and its startup.py starts StrikeLines.
bool StartupRunsScript() {
	if (!g_pythonScript)
		return false;
	std::string text;
	if (!ReadWholeFile(g_configDir + L"\\PythonScript\\scripts\\startup.py", text, 16LL << 20))
		return false;
	const std::string word = "import strike_lines";
	size_t p = 0;
	while (p < text.size()) {
		size_t eol = text.find('\n', p);
		if (eol == std::string::npos)
			eol = text.size();
		size_t s = p;
		while (s < eol && (text[s] == ' ' || text[s] == '\t'))
			++s;
		if (text.compare(s, word.size(), word) == 0) {
			size_t after = s + word.size();
			if (after >= eol || !(isalnum((unsigned char)text[after]) || text[after] == '_'))
				return true;
		}
		p = eol + 1;
	}
	return false;
}

void StopForScript() {
	WriteNow();
	if (g_store.Pending())
		WriteNow(true);  // last try; keeps the changes in a .unsaved file if it fails
	StopSaveTimer();
	StopLoadTimer();
	g_ready = false;
	g_off = true;
	g_offReason = MSG_SCRIPT_STARTED;
	for (const View &v : g_view) {
		v.Call(SCI_SETMARGINWIDTHN, g_margin, 0);
		v.Call(SCI_SETMARGINMASKN, g_margin, 0);
		v.Call(SCI_SETMARGINSENSITIVEN, g_margin, 0);
		Sci_Position len = v.Call(SCI_GETLENGTH);
		sptr_t was = v.Call(SCI_GETINDICATORCURRENT);
		for (int ind : g_ind) {
			v.Call(SCI_SETINDICATORCURRENT, ind);
			if (len > 0)
				v.Call(SCI_INDICATORCLEARRANGE, 0, len);
		}
		v.Call(SCI_SETINDICATORCURRENT, was);
		v.Call(SCI_MARKERDELETEALL, g_marker);
	}
	Log(L"stopped: the Python Script version of StrikeLines was started");
	ShowLater(MSG_SCRIPT_STARTED);
}

// ---- events ------------------------------------------------------------------
void OnReady() {
	if (g_ready || g_off)
		return;
	g_view[0] = MakeView(g_npp._scintillaMainHandle);
	g_view[1] = MakeView(g_npp._scintillaSecondHandle);
	wchar_t dir[MAX_PATH * 4] = {};
	Npp(NPPM_GETPLUGINSCONFIGDIR, MAX_PATH * 4 - 1, (LPARAM)dir);
	g_configDir = dir;
	if (g_configDir.empty()) {
		g_off = true;
		g_offReason = L"Notepad++ did not give a settings folder, so StrikeLines could not start.";
		return;
	}
	LogSetPath(g_configDir + L"\\strikelines.log");
	g_pythonScript = GetModuleHandleW(L"PythonScript.dll") != nullptr;
	if (StartupRunsScript()) {
		g_off = true;
		g_offReason = MSG_SCRIPT_INSTALLED;
		Log(L"off: the Python Script version of StrikeLines starts from startup.py");
		ShowLater(MSG_SCRIPT_INSTALLED);
		return;
	}
	if (!OpenMd5()) {
		g_off = true;
		g_offReason = L"Windows could not provide MD5 hashing, so StrikeLines could not start.";
		Log(L"ERROR start: MD5 is not available");
		return;
	}

	// A marker and two indicators of our own. A Notepad++ that does not know the
	// message leaves start alone: use the fixed numbers. One that knows it but has
	// none left: stop, rather than share another plugin's.
	int start = -1;
	if (Npp(NPPM_ALLOCATEMARKER, 1, (LPARAM)&start) && start > 0 && start < 32) {
		g_marker = start;
	} else if (start == -1) {
		g_marker = FALLBACK_MARKER;
	} else {
		g_off = true;
		g_offReason = L"Notepad++ has no free marker left (other plugins have taken them), so StrikeLines is off "
		              L"for this session.";
		Log(L"off: no free marker");
		return;
	}
	g_bit = 1u << g_marker;
	LRESULT ver = Npp(NPPM_GETNPPVERSION, TRUE);
	if (HIWORD(ver) > 8 || (HIWORD(ver) == 8 && LOWORD(ver) >= 560)) {  // NPPM_ALLOCATEINDICATOR: 8.5.6 and later
		start = -1;
		if (Npp(NPPM_ALLOCATEINDICATOR, 2, (LPARAM)&start) && start > 0) {
			g_ind[0] = start;
			g_ind[1] = start + 1;
		} else {
			g_off = true;
			g_offReason = L"Notepad++ has no free indicators left (other plugins have taken them), so StrikeLines is "
			              L"off for this session.";
			Log(L"off: no free indicators");
			return;
		}
	}
	for (int i = 0; i < 2; ++i)
		g_width[i] = MarginWidth(g_view[i]);
	g_margin = ChooseMargin();
	SetupView(0);
	SetupView(1);

	g_store.Open(g_configDir + L"\\strikelines.json");
	g_store.Load();
	try {
		PurgeUntitled();
	} catch (...) {
		Log(L"ERROR purge");
	}
	g_ready = true;
	if (g_pythonScript && (ScriptColumnIn(g_view[0]) || ScriptColumnIn(g_view[1]))) {
		StopForScript();
		return;
	}
	int a = ActiveView();
	for (int v : {a, 1 - a}) {
		UINT_PTR bid = BufferOfView(v);
		if (bid && !g_buf[bid].loaded)
			ApplySaved(v, bid);
	}
	if (!g_store.Loaded())
		g_loadTimer = SetTimer(nullptr, 0, LOAD_RETRY_MS, LoadTimerProc);
	Log(L"started " STRIKELINES_VERSION_WSTR L" (plugin), column " + std::to_wstring(g_margin) + L", marker " +
	    std::to_wstring(g_marker) + L", indicators " + std::to_wstring(g_ind[0]) + L", " + std::to_wstring(g_ind[1]));
}

void OnMarginClick(int v, const SCNotification *n) {
	if (n->margin != g_margin)
		return;
	UINT_PTR bid = BufferOfView(v);
	if (!bid)
		return;
	const View &view = g_view[v];
	Sci_Position line = view.Call(SCI_LINEFROMPOSITION, n->position);
	std::vector<Sci_Position> selected = SelectedLines(view);
	std::vector<Sci_Position> lines;
	if (selected.size() > 1 && std::binary_search(selected.begin(), selected.end(), line))
		lines = selected;
	else
		lines.push_back(line);
	ToggleLines(v, bid, lines, line);
}

void OnModified(int v, const SCNotification *n) {
	int mt = n->modificationType;
	if (!(mt & (SC_MOD_INSERTTEXT | SC_MOD_DELETETEXT)) || g_closing)
		return;
	UINT_PTR bid = BufferOfView(v);
	if (!bid)
		return;
	int a = ActiveView();
	if (v != a && BufferOfView(a) == bid)
		return;  // the same document in both views: both report the edit, handle it once
	const View &view = g_view[v];
	Sci_Position total = view.Call(SCI_GETLENGTH);
	BufState &bs = g_buf[bid];
	bs.knownLen = total;
	bs.hasLen = true;
	if (bs.cleared)
		return;  // being refilled; the next screen update reapplies
	if (total == 0 && !(mt & SC_MOD_INSERTTEXT)) {
		// Emptied (select-all + delete, or a reload): the markers went with the
		// text. Keep the record; the next screen update with text puts the strikes
		// back on the matching lines (so undo brings them back).
		if (HasRecord(bid))
			bs.cleared = true;
		return;
	}
	if (view.Call(SCI_MARKERNEXT, 0, g_bit) == -1)
		return;  // nothing struck in this file
	Sci_Position pos = std::min(n->position, total);
	Sci_Position added = (mt & SC_MOD_INSERTTEXT) ? n->length : 0;
	SyncRange(view, view.Call(SCI_LINEFROMPOSITION, pos), view.Call(SCI_LINEFROMPOSITION, std::min(pos + added, total)));
	bs.dirty = true;
	// Record now, at most every CAPTURE_GAP_MS, so a Replace All over thousands of
	// lines stays fast; the screen update after it records the rest.
	if (GetTickCount64() - bs.lastCapture >= CAPTURE_GAP_MS)
		CaptureAndSave(bid);
}

void OnUpdateUI(int v) {
	if (g_closing)
		return;
	if (g_pythonScript) {
		ULONGLONG now = GetTickCount64();
		if (now - g_lastScriptCheck >= SCRIPT_CHECK_MS) {
			g_lastScriptCheck = now;
			if (ScriptColumnIn(g_view[0]) || ScriptColumnIn(g_view[1])) {
				StopForScript();
				return;
			}
		}
	}
	if (ViewNeedsSetup(v))
		SetupView(v);
	UINT_PTR bid = BufferOfView(v);
	if (!bid)
		return;
	const View &view = g_view[v];
	BufState &bs = g_buf[bid];
	Sci_Position length = view.Call(SCI_GETLENGTH);
	if (bs.cleared) {
		view.Call(SCI_MARKERDELETEALL, g_marker);
		if (length) {
			bs.cleared = false;
			ApplySaved(v, bid);
			CaptureAndSave(bid);
		}
	} else if (!bs.loaded) {
		ApplySaved(v, bid);
	} else if (bs.hasLen && bs.knownLen != length && !bs.key.empty()) {
		// The text changed while no view showed it. A reload from disk clears the
		// document first, which leaves every marker on line 0: put the strikes back
		// by line text. An edit made elsewhere (Replace All in all open files) moved
		// the markers along with their lines: keep them.
		Sci_Position first = view.Call(SCI_MARKERNEXT, 0, g_bit);
		bool moved = first > 0 || (first == 0 && view.Call(SCI_MARKERNEXT, 1, g_bit) != -1);
		if (moved) {
			SyncRange(view, 0, view.Call(SCI_GETLINECOUNT) - 1);
		} else {
			view.Call(SCI_MARKERDELETEALL, g_marker);
			ApplySaved(v, bid);
		}
		CaptureAndSave(bid);
	} else if (HasRecord(bid) && view.Call(SCI_MARKERNEXT, 0, g_bit) == -1) {
		// Strikes on record but none on screen: the file was reloaded from disk
		// while not shown. Put them back on the lines with the same text.
		ApplySaved(v, bid);
		CaptureAndSave(bid);
	} else if (bs.dirty || bs.key != KeyFor(bid)) {
		CaptureAndSave(bid);  // end of a fast batch of edits, or renamed
	}
	bs.knownLen = view.Call(SCI_GETLENGTH);
	bs.hasLen = true;
}

void OnZoom(int v) {
	g_width[v] = MarginWidth(g_view[v]);
	SetupView(v);
}

// Move bid's record to its current name (saved as a file, or renamed).
bool RenameRecord(UINT_PTR bid) {
	auto it = g_buf.find(bid);
	if (it == g_buf.end() || it->second.key.empty())
		return false;
	std::string next = KeyFor(bid);
	if (next.empty() || next == it->second.key)
		return false;
	std::string old = it->second.key;
	it->second.key = next;
	return g_store.Move(old, next);
}

void OnFileSaved(UINT_PTR bid) {
	RenameRecord(bid);
	if (ViewShowing(bid) >= 0)
		Capture(bid);
	WriteNow();
}

void OnFileRenamed(UINT_PTR bid) {
	if (RenameRecord(bid))
		WriteNow();
}

void OnBeforeClose(UINT_PTR bid) {
	if (g_closing)
		return;
	if (ViewShowing(bid) >= 0)
		Capture(bid);
	WriteNow();
}

void OnFileClosed(UINT_PTR bid) {
	std::string key;
	auto it = g_buf.find(bid);
	if (it != g_buf.end()) {
		key = it->second.key;
		g_buf.erase(it);
	}
	// An unsaved tab closed by the user (not by exiting) is gone for good.
	if (g_closing || key.empty() || !IsUntitled(key))
		return;
	if (g_store.Remove(key))
		WriteNow();
}

void OnBeforeShutdown() {
	// Notepad++ is about to close every tab (it saves the session first). Record
	// the tabs on screen, write the file, and ignore the tab closing that
	// follows, so unsaved tabs keep their strikes for the next start.
	int a = ActiveView();
	for (int v : {a, 1 - a}) {
		UINT_PTR bid = BufferOfView(v);
		auto it = g_buf.find(bid);
		if (bid && it != g_buf.end() && it->second.dirty)
			Capture(bid);
	}
	g_closing = true;
	WriteNow();
}

void OnShutdown() {
	g_closing = true;
	if (g_ready)
		WriteNow(true);
	StopSaveTimer();
	StopLoadTimer();
	g_ready = false;
	g_store.Close();
	if (g_md5) {
		BCryptCloseAlgorithmProvider(g_md5, 0);
		g_md5 = nullptr;
	}
}

template <class F> void Guard(const wchar_t *where, F f) {
	try {
		f();
	} catch (const std::exception &e) {
		Log(std::wstring(L"ERROR ") + where + L": " + FromUtf8(e.what()));
	} catch (...) {
		Log(std::wstring(L"ERROR ") + where);
	}
}

// ---- menu --------------------------------------------------------------------
void __cdecl CmdAbout();

void __cdecl CmdToggle() {
	Guard(L"toggle", [] {
		if (!g_ready) {
			CmdAbout();
			return;
		}
		int v = ActiveView();
		UINT_PTR bid = BufferOfView(v);
		if (!bid)
			return;
		const View &view = g_view[v];
		std::vector<Sci_Position> selected = SelectedLines(view);
		if (selected.empty())
			return;
		Sci_Position caret = view.Call(SCI_LINEFROMPOSITION, view.Call(SCI_GETCURRENTPOS));
		Sci_Position ref = std::binary_search(selected.begin(), selected.end(), caret) ? caret : selected[0];
		ToggleLines(v, bid, selected, ref);
	});
}

void __cdecl CmdAbout() {
	std::wstring s = L"StrikeLines " STRIKELINES_VERSION_WSTR L"\nA strike-through column for Notepad++.\n\n";
	if (g_ready) {
		s += L"Click the column beside a line to strike it through; click again to clear it. "
		     L"Select several lines and click inside the selection to toggle them all.\n\n"
		     L"Keyboard: Settings > Shortcut Mapper > Plugin commands > Toggle Strike.\n\n";
		s += L"Column " + std::to_wstring(g_margin) + L" (marker " + std::to_wstring(g_marker) + L", indicators " +
		     std::to_wstring(g_ind[0]) + L" and " + std::to_wstring(g_ind[1]) + L").\nStrikes are kept in:\n" +
		     g_store.Path();
	} else if (g_off) {
		s += g_offReason;
	} else {
		s += L"Not started yet.";
	}
	s += L"\n\nhttps://github.com/dariusoh/StrikeLines\nMIT License";
	MessageBoxW(g_npp._nppHandle, s.c_str(), L"About StrikeLines", MB_OK | MB_ICONINFORMATION);
}

void SetItem(int i, const wchar_t *name, PFUNCPLUGINCMD fn) {
	wcsncpy_s(g_funcs[i]._itemName, name, _TRUNCATE);
	g_funcs[i]._pFunc = fn;
	g_funcs[i]._init2Check = false;
	g_funcs[i]._pShKey = nullptr;
}

}  // namespace

// ---- exports -----------------------------------------------------------------
BOOL APIENTRY DllMain(HINSTANCE, DWORD, LPVOID) { return TRUE; }

extern "C" __declspec(dllexport) BOOL isUnicode() { return TRUE; }

extern "C" __declspec(dllexport) const wchar_t *getName() { return L"StrikeLines"; }

extern "C" __declspec(dllexport) void setInfo(NppData data) {
	g_npp = data;
	SetItem(0, L"Toggle Strike", CmdToggle);
	SetItem(1, L"", nullptr);  // separator
	SetItem(2, L"About StrikeLines", CmdAbout);
}

extern "C" __declspec(dllexport) FuncItem *getFuncsArray(int *count) {
	*count = 3;
	return g_funcs;
}

extern "C" __declspec(dllexport) void beNotified(SCNotification *n) {
	if (!n)
		return;
	unsigned int code = n->nmhdr.code;
	if (n->nmhdr.hwndFrom == g_npp._nppHandle) {
		UINT_PTR bid = (UINT_PTR)n->nmhdr.idFrom;
		if (code == NPPN_READY) {
			Guard(L"start", [] { OnReady(); });
			return;
		}
		if (!g_ready)
			return;
		switch (code) {
		case NPPN_FILESAVED: Guard(L"file saved", [bid] { OnFileSaved(bid); }); break;
		case NPPN_FILERENAMED: Guard(L"file renamed", [bid] { OnFileRenamed(bid); }); break;
		case NPPN_FILEBEFORECLOSE: Guard(L"file close", [bid] { OnBeforeClose(bid); }); break;
		case NPPN_FILECLOSED: Guard(L"file closed", [bid] { OnFileClosed(bid); }); break;
		case NPPN_BEFORESHUTDOWN: Guard(L"shutdown", [] { OnBeforeShutdown(); }); break;
		case NPPN_CANCELSHUTDOWN: g_closing = false; break;
		case NPPN_SHUTDOWN: Guard(L"shutdown", [] { OnShutdown(); }); break;
		default: break;
		}
		return;
	}
	if (!g_ready)
		return;
	int v = ViewOfHwnd(n->nmhdr.hwndFrom);
	if (v < 0)
		return;  // not an editor view (tab bars, Notepad++'s hidden editor)
	switch (code) {
	case SCN_MARGINCLICK: Guard(L"margin click", [v, n] { OnMarginClick(v, n); }); break;
	case SCN_MODIFIED: Guard(L"edit", [v, n] { OnModified(v, n); }); break;
	case SCN_UPDATEUI: Guard(L"update", [v] { OnUpdateUI(v); }); break;
	case SCN_ZOOM: Guard(L"zoom", [v] { OnZoom(v); }); break;
	default: break;
	}
}

extern "C" __declspec(dllexport) LRESULT messageProc(UINT, WPARAM, LPARAM) { return TRUE; }
