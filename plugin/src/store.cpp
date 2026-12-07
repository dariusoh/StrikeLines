// StrikeLines: a strike-through column for Notepad++
// Copyright (c) 2026 dariusoh
// Released under the MIT License (see LICENSE).
#include "store.h"

#include <shlobj.h>
#include <algorithm>
#include <cstdio>
#include <cstring>

// ---- text --------------------------------------------------------------------
std::string ToUtf8(const std::wstring &s) {
	if (s.empty())
		return std::string();
	int n = WideCharToMultiByte(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0, nullptr, nullptr);
	std::string out(n > 0 ? n : 0, '\0');
	if (n > 0)
		WideCharToMultiByte(CP_UTF8, 0, s.data(), (int)s.size(), &out[0], n, nullptr, nullptr);
	return out;
}

std::wstring FromUtf8(const std::string &s) {
	if (s.empty())
		return std::wstring();
	int n = MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), nullptr, 0);
	std::wstring out(n > 0 ? n : 0, L'\0');
	if (n > 0)
		MultiByteToWideChar(CP_UTF8, 0, s.data(), (int)s.size(), &out[0], n);
	return out;
}

static std::wstring Stamp(bool forFileName) {
	SYSTEMTIME t;
	GetLocalTime(&t);
	wchar_t buf[32];
	if (forFileName)
		swprintf_s(buf, L"%04u%02u%02u-%02u%02u%02u", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
	else
		swprintf_s(buf, L"%04u-%02u-%02u %02u:%02u:%02u", t.wYear, t.wMonth, t.wDay, t.wHour, t.wMinute, t.wSecond);
	return buf;
}

// ---- log ---------------------------------------------------------------------
static std::wstring g_logPath;

void LogSetPath(const std::wstring &path) { g_logPath = path; }

void Log(const std::wstring &line) {
	if (g_logPath.empty())
		return;
	WIN32_FILE_ATTRIBUTE_DATA info;
	if (GetFileAttributesExW(g_logPath.c_str(), GetFileExInfoStandard, &info) &&
	    (info.nFileSizeHigh || info.nFileSizeLow > 200000))
		DeleteFileW(g_logPath.c_str());
	HANDLE h = CreateFileW(g_logPath.c_str(), FILE_APPEND_DATA, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE,
	                       nullptr, OPEN_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (h == INVALID_HANDLE_VALUE)
		return;
	std::string text = ToUtf8(Stamp(false) + L" " + line) + "\r\n";
	DWORD done = 0;
	WriteFile(h, text.data(), (DWORD)text.size(), &done, nullptr);
	CloseHandle(h);
}

// ---- JSON --------------------------------------------------------------------
const JValue *JValue::Get(const std::string &name) const {
	for (const auto &m : members)
		if (m.first == name)
			return &m.second;
	return nullptr;
}

void JValue::Set(const std::string &name, JValue value) {
	for (auto &m : members)
		if (m.first == name) {
			m.second = std::move(value);
			return;
		}
	members.emplace_back(name, std::move(value));
}

namespace {

void AppendCodePoint(std::string &out, unsigned cp) {
	// Lone surrogates are kept as three bytes, as Python 2 writes them.
	if (cp < 0x80) {
		out += (char)cp;
	} else if (cp < 0x800) {
		out += (char)(0xC0 | (cp >> 6));
		out += (char)(0x80 | (cp & 0x3F));
	} else if (cp < 0x10000) {
		out += (char)(0xE0 | (cp >> 12));
		out += (char)(0x80 | ((cp >> 6) & 0x3F));
		out += (char)(0x80 | (cp & 0x3F));
	} else {
		out += (char)(0xF0 | (cp >> 18));
		out += (char)(0x80 | ((cp >> 12) & 0x3F));
		out += (char)(0x80 | ((cp >> 6) & 0x3F));
		out += (char)(0x80 | (cp & 0x3F));
	}
}

struct Parser {
	const std::string &s;
	size_t i = 0;
	int depth = 0;
	std::string error;

	explicit Parser(const std::string &text) : s(text) {}

	bool Fail(const char *what) {
		if (error.empty()) {
			char buf[96];
			sprintf_s(buf, "%s at byte %zu", what, i);
			error = buf;
		}
		return false;
	}
	void Space() {
		while (i < s.size() && (s[i] == ' ' || s[i] == '\t' || s[i] == '\n' || s[i] == '\r'))
			++i;
	}
	bool Literal(const char *word) {
		size_t n = strlen(word);
		if (s.compare(i, n, word) != 0)
			return Fail("unexpected word");
		i += n;
		return true;
	}
	bool Hex4(unsigned &v) {
		if (i + 4 > s.size())
			return Fail("short \\u escape");
		v = 0;
		for (int k = 0; k < 4; ++k) {
			char c = s[i++];
			v <<= 4;
			if (c >= '0' && c <= '9')
				v |= c - '0';
			else if (c >= 'a' && c <= 'f')
				v |= c - 'a' + 10;
			else if (c >= 'A' && c <= 'F')
				v |= c - 'A' + 10;
			else
				return Fail("bad \\u escape");
		}
		return true;
	}
	bool String(std::string &out) {
		if (i >= s.size() || s[i] != '"')
			return Fail("expected a string");
		++i;
		while (true) {
			if (i >= s.size())
				return Fail("unterminated string");
			unsigned char c = (unsigned char)s[i++];
			if (c == '"')
				return true;
			if (c < 0x20)
				return Fail("control character in string");
			if (c != '\\') {
				out += (char)c;
				continue;
			}
			if (i >= s.size())
				return Fail("unterminated escape");
			char e = s[i++];
			switch (e) {
			case '"': out += '"'; break;
			case '\\': out += '\\'; break;
			case '/': out += '/'; break;
			case 'b': out += '\b'; break;
			case 'f': out += '\f'; break;
			case 'n': out += '\n'; break;
			case 'r': out += '\r'; break;
			case 't': out += '\t'; break;
			case 'u': {
				unsigned cp;
				if (!Hex4(cp))
					return false;
				if (cp >= 0xD800 && cp <= 0xDBFF && i + 6 <= s.size() && s[i] == '\\' && s[i + 1] == 'u') {
					size_t back = i;
					i += 2;
					unsigned lo;
					if (!Hex4(lo))
						return false;
					if (lo >= 0xDC00 && lo <= 0xDFFF)
						cp = 0x10000 + ((cp - 0xD800) << 10) + (lo - 0xDC00);
					else
						i = back;
				}
				AppendCodePoint(out, cp);
				break;
			}
			default:
				return Fail("bad escape");
			}
		}
	}
	bool Number(JValue &v) {
		size_t start = i;
		if (s[i] == '-')
			++i;
		if (i >= s.size() || !isdigit((unsigned char)s[i]))
			return Fail("bad number");
		if (s[i] == '0')
			++i;
		else
			while (i < s.size() && isdigit((unsigned char)s[i]))
				++i;
		if (i < s.size() && s[i] == '.') {
			++i;
			if (i >= s.size() || !isdigit((unsigned char)s[i]))
				return Fail("bad number");
			while (i < s.size() && isdigit((unsigned char)s[i]))
				++i;
		}
		if (i < s.size() && (s[i] == 'e' || s[i] == 'E')) {
			++i;
			if (i < s.size() && (s[i] == '+' || s[i] == '-'))
				++i;
			if (i >= s.size() || !isdigit((unsigned char)s[i]))
				return Fail("bad number");
			while (i < s.size() && isdigit((unsigned char)s[i]))
				++i;
		}
		v.kind = JValue::Number;
		v.text = s.substr(start, i - start);
		return true;
	}
	bool Value(JValue &v) {
		if (++depth > 64)
			return Fail("nested too deep");
		Space();
		if (i >= s.size())
			return Fail("unexpected end");
		bool ok;
		char c = s[i];
		if (c == '{') {
			ok = Object(v);
		} else if (c == '[') {
			ok = Array(v);
		} else if (c == '"') {
			v.kind = JValue::String;
			ok = String(v.text);
		} else if (c == 't') {
			v.kind = JValue::Bool;
			v.boolean = true;
			ok = Literal("true");
		} else if (c == 'f') {
			v.kind = JValue::Bool;
			ok = Literal("false");
		} else if (c == 'n') {
			ok = Literal("null");
		} else if (c == '-' || isdigit((unsigned char)c)) {
			ok = Number(v);
		} else {
			ok = Fail("unexpected character");
		}
		--depth;
		return ok;
	}
	bool Object(JValue &v) {
		v.kind = JValue::Object;
		++i;
		Space();
		if (i < s.size() && s[i] == '}') {
			++i;
			return true;
		}
		while (true) {
			Space();
			std::string name;
			if (!String(name))
				return false;
			Space();
			if (i >= s.size() || s[i] != ':')
				return Fail("expected ':'");
			++i;
			JValue member;
			if (!Value(member))
				return false;
			v.Set(name, std::move(member));  // a repeated name: the last one wins
			Space();
			if (i < s.size() && s[i] == ',') {
				++i;
				continue;
			}
			if (i < s.size() && s[i] == '}') {
				++i;
				return true;
			}
			return Fail("expected ',' or '}'");
		}
	}
	bool Array(JValue &v) {
		v.kind = JValue::Array;
		++i;
		Space();
		if (i < s.size() && s[i] == ']') {
			++i;
			return true;
		}
		while (true) {
			JValue item;
			if (!Value(item))
				return false;
			v.items.push_back(std::move(item));
			Space();
			if (i < s.size() && s[i] == ',') {
				++i;
				continue;
			}
			if (i < s.size() && s[i] == ']') {
				++i;
				return true;
			}
			return Fail("expected ',' or ']'");
		}
	}
};

void WriteString(std::string &out, const std::string &s) {
	out += '"';
	for (unsigned char c : s) {
		switch (c) {
		case '"': out += "\\\""; break;
		case '\\': out += "\\\\"; break;
		case '\n': out += "\\n"; break;
		case '\r': out += "\\r"; break;
		case '\t': out += "\\t"; break;
		case '\b': out += "\\b"; break;
		case '\f': out += "\\f"; break;
		default:
			if (c < 0x20) {
				char buf[8];
				sprintf_s(buf, "\\u%04x", c);
				out += buf;
			} else {
				out += (char)c;
			}
		}
	}
	out += '"';
}

std::vector<const std::pair<std::string, JValue> *> Sorted(const JValue &obj) {
	std::vector<const std::pair<std::string, JValue> *> out;
	for (const auto &m : obj.members)
		out.push_back(&m);
	std::sort(out.begin(), out.end(), [](auto a, auto b) { return a->first < b->first; });
	return out;
}

// Compact below the given depth, one member per line above it.
void WriteValue(std::string &out, const JValue &v, int prettyDepth, int depth) {
	switch (v.kind) {
	case JValue::Null: out += "null"; return;
	case JValue::Bool: out += v.boolean ? "true" : "false"; return;
	case JValue::Number: out += v.text; return;
	case JValue::String: WriteString(out, v.text); return;
	case JValue::Array:
		out += '[';
		for (size_t k = 0; k < v.items.size(); ++k) {
			if (k)
				out += ", ";
			WriteValue(out, v.items[k], prettyDepth, depth + 1);
		}
		out += ']';
		return;
	case JValue::Object: {
		auto members = Sorted(v);
		if (members.empty()) {
			out += "{}";
			return;
		}
		bool pretty = depth < prettyDepth;
		out += '{';
		for (size_t k = 0; k < members.size(); ++k) {
			if (k)
				out += pretty ? "," : ", ";
			if (pretty) {
				out += '\n';
				out.append(depth + 1, ' ');
			}
			WriteString(out, members[k]->first);
			out += ": ";
			WriteValue(out, members[k]->second, prettyDepth, depth + 1);
		}
		if (pretty) {
			out += '\n';
			out.append(depth, ' ');
		}
		out += '}';
		return;
	}
	}
}

bool IsInteger(const std::string &t) {
	size_t k = (!t.empty() && t[0] == '-') ? 1 : 0;
	if (k >= t.size() || t.size() - k > 18)
		return false;
	for (; k < t.size(); ++k)
		if (!isdigit((unsigned char)t[k]))
			return false;
	return true;
}

JValue NumberValue(long long n) {
	JValue v;
	v.kind = JValue::Number;
	v.text = std::to_string(n);
	return v;
}

JValue StringValue(const std::string &s) {
	JValue v;
	v.kind = JValue::String;
	v.text = s;
	return v;
}

}  // namespace

bool ParseJson(const std::string &in, JValue &out, std::string &error) {
	std::string text = in;
	if (text.size() >= 3 && (unsigned char)text[0] == 0xEF && (unsigned char)text[1] == 0xBB && (unsigned char)text[2] == 0xBF)
		text.erase(0, 3);
	Parser p(text);
	out = JValue();
	if (!p.Value(out)) {
		error = p.error;
		return false;
	}
	p.Space();
	if (p.i != text.size()) {
		error = "extra data after the end";
		return false;
	}
	return true;
}

std::string WriteStoreJson(const JValue &root) {
	std::string out;
	WriteValue(out, root, 2, 0);  // the top level and each file on its own line
	out += '\n';
	return out;
}

// ---- store -------------------------------------------------------------------
void Store::Open(const std::wstring &path) {
	path_ = path;
	std::wstring lower = path;
	CharLowerBuffW(&lower[0], (DWORD)lower.size());
	unsigned long long h = 1469598103934665603ULL;  // FNV-1a over the lower-case path
	for (wchar_t c : lower) {
		h ^= (unsigned)c;
		h *= 1099511628211ULL;
	}
	wchar_t name[80];
	swprintf_s(name, L"Local\\StrikeLines.store.%016llx", h);
	mutexName_ = name;
	mutex_ = CreateMutexW(nullptr, FALSE, name);
	if (!mutex_)
		Log(L"ERROR lock: CreateMutex failed, code " + std::to_wstring(GetLastError()));
}

void Store::Close() {
	if (mutex_) {
		CloseHandle(mutex_);
		mutex_ = nullptr;
	}
}

// Without the lock nothing reads for a merge or writes: another Notepad++ could
// be halfway through its own write.
bool Store::Lock(DWORD timeoutMs) {
	if (!mutex_ && !mutexName_.empty())
		mutex_ = CreateMutexW(nullptr, FALSE, mutexName_.c_str());
	if (!mutex_)
		return false;
	DWORD r = WaitForSingleObject(mutex_, timeoutMs);
	return r == WAIT_OBJECT_0 || r == WAIT_ABANDONED;
}

void Store::Unlock() {
	if (mutex_)
		ReleaseMutex(mutex_);
}

Store::ReadResult Store::ReadFileInto(std::map<std::string, JValue> &files,
                                      std::vector<std::pair<std::string, JValue>> &top) {
	files.clear();
	top.clear();
	HANDLE h = CreateFileW(path_.c_str(), GENERIC_READ, FILE_SHARE_READ | FILE_SHARE_WRITE | FILE_SHARE_DELETE, nullptr,
	                       OPEN_EXISTING, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (h == INVALID_HANDLE_VALUE) {
		DWORD code = GetLastError();
		if (code == ERROR_FILE_NOT_FOUND || code == ERROR_PATH_NOT_FOUND)
			return ReadResult::Missing;
		Log(L"ERROR read store: open failed, code " + std::to_wstring(code));
		return ReadResult::Failed;
	}
	LARGE_INTEGER size{};
	bool ok = GetFileSizeEx(h, &size) && size.QuadPart < (256LL << 20);
	std::string data;
	if (ok && size.QuadPart > 0) {
		data.resize((size_t)size.QuadPart);
		DWORD got = 0;
		ok = ReadFile(h, &data[0], (DWORD)data.size(), &got, nullptr) && got == data.size();
	}
	DWORD code = GetLastError();
	CloseHandle(h);
	if (!ok) {
		Log(L"ERROR read store: read failed, code " + std::to_wstring(code));
		return ReadResult::Failed;
	}
	if (data.empty())
		return ReadResult::Missing;  // nothing in it to keep

	JValue root;
	std::string error;
	const JValue *list = nullptr;
	bool valid = ParseJson(data, root, error);
	if (valid && root.kind == JValue::Object) {
		list = root.Get("files");
		if (!list || list->kind != JValue::Object) {
			valid = false;
			error = "no \"files\" object";
		}
	} else if (valid) {
		valid = false;
		error = "not an object";
	}
	if (!valid) {
		// Keep the damaged file for the user; start from nothing.
		std::wstring bad = path_ + L".bad-" + Stamp(true);
		std::wstring target = bad;
		for (int k = 2; GetFileAttributesW(target.c_str()) != INVALID_FILE_ATTRIBUTES && k < 100; ++k)
			target = bad + L"-" + std::to_wstring(k);
		if (MoveFileExW(path_.c_str(), target.c_str(), MOVEFILE_WRITE_THROUGH)) {
			Log(L"ERROR the strike file could not be read (" + FromUtf8(error) + L"); kept it as " + target);
			return ReadResult::Corrupt;
		}
		Log(L"ERROR the strike file could not be read (" + FromUtf8(error) + L") and could not be renamed, code " +
		    std::to_wstring(GetLastError()));
		return ReadResult::Failed;  // never write over it
	}
	for (const auto &m : list->members)
		files[m.first] = m.second;
	for (auto &m : root.members)
		if (m.first != "files")
			top.push_back(m);
	return ReadResult::Ok;
}

void Store::Load() {
	ReadResult r = ReadResult::Failed;
	if (Lock(5000)) {  // not locked: read later (LateLoad), never set a file aside unlocked
		for (int attempt = 0; attempt < 10; ++attempt) {
			r = ReadFileInto(files_, top_);
			if (r != ReadResult::Failed)
				break;
			Sleep(50);
		}
		Unlock();
	}
	touched_.clear();
	late_.clear();
	loaded_ = r != ReadResult::Failed;
	if (!loaded_) {
		files_.clear();
		top_.clear();
		Log(L"ERROR could not read the strike file at start; trying again, and nothing is written to it until then");
	}
}

namespace {

std::vector<StrikeLine> LinesOf(const JValue &record) {
	std::vector<StrikeLine> out;
	if (record.kind != JValue::Object)
		return out;
	const JValue *lines = record.Get("lines");
	if (!lines || lines->kind != JValue::Array)
		return out;
	for (const auto &item : lines->items) {
		if (item.kind != JValue::Array || item.items.size() != 2)
			continue;
		const JValue &n = item.items[0], &h = item.items[1];
		if (n.kind != JValue::Number || !IsInteger(n.text) || h.kind != JValue::String)
			continue;
		out.push_back({_strtoi64(n.text.c_str(), nullptr, 10), h.text});
	}
	return out;
}

JValue LinesValue(const std::vector<StrikeLine> &lines) {
	JValue list;
	list.kind = JValue::Array;
	for (const auto &l : lines) {
		JValue pair;
		pair.kind = JValue::Array;
		pair.items.push_back(NumberValue(l.line));
		pair.items.push_back(StringValue(l.hash));
		list.items.push_back(std::move(pair));
	}
	return list;
}

}  // namespace

bool Store::LateLoad() {
	if (loaded_)
		return true;
	if (!Lock(2000))
		return false;
	std::map<std::string, JValue> disk;
	std::vector<std::pair<std::string, JValue>> top;
	ReadResult r = ReadFileInto(disk, top);
	if (r == ReadResult::Failed) {
		Unlock();
		return false;
	}
	// Every record in memory was made this session, while the saved ones could
	// not be seen: keep the lines of both. A record removed this session stays
	// as saved (its saved lines were never shown, so they were never cleared).
	std::map<std::string, std::vector<StrikeLine>> late;
	for (const auto &mine : files_) {
		auto it = disk.find(mine.first);
		if (it == disk.end() || it->second.kind != JValue::Object) {
			late[mine.first];  // nothing saved to add
			disk[mine.first] = mine.second;
			continue;
		}
		std::vector<StrikeLine> saved = LinesOf(it->second);
		late[mine.first] = saved;
		std::map<long long, std::string> byLine;
		for (const StrikeLine &l : saved)
			byLine[l.line] = l.hash;
		for (const StrikeLine &l : LinesOf(mine.second))
			byLine[l.line] = l.hash;  // this session's text wins on the same line
		std::vector<StrikeLine> merged;
		for (const auto &p : byLine)
			merged.push_back({p.first, p.second});
		JValue record = it->second;  // keep members this plugin does not know
		record.Set("lines", LinesValue(merged));
		if (const JValue *when = mine.second.Get("saved"))
			record.Set("saved", *when);
		it->second = std::move(record);
	}
	std::set<std::string> touched;
	for (const auto &mine : files_)
		touched.insert(mine.first);
	files_.swap(disk);
	top_.swap(top);
	touched_.swap(touched);
	late_.swap(late);
	loaded_ = true;
	Unlock();
	Log(L"the strike file can be read again; its strikes and this session's are kept together");
	return true;
}

bool Store::LateLines(const std::string &key, std::vector<StrikeLine> &out) const {
	auto it = late_.find(key);
	if (it == late_.end())
		return false;
	out = it->second;
	return true;
}

std::vector<StrikeLine> Store::Get(const std::string &key) const {
	auto it = files_.find(key);
	if (it == files_.end())
		return std::vector<StrikeLine>();
	return LinesOf(it->second);
}

bool Store::HasLines(const std::string &key) const {
	auto it = files_.find(key);
	if (it == files_.end() || it->second.kind != JValue::Object)
		return false;
	const JValue *lines = it->second.Get("lines");
	return lines && lines->kind == JValue::Array && !lines->items.empty();
}

bool Store::Put(const std::string &key, const std::vector<StrikeLine> &lines, long long now) {
	if (lines.empty())
		return Remove(key);
	auto it = files_.find(key);
	JValue record;
	if (it != files_.end() && it->second.kind == JValue::Object) {
		const JValue *old = it->second.Get("lines");
		if (old && old->kind == JValue::Array && old->items.size() == lines.size() && Get(key) == lines)
			return false;
		record = it->second;  // keep members this plugin does not know
	} else {
		record.kind = JValue::Object;
	}
	record.Set("lines", LinesValue(lines));
	record.Set("saved", NumberValue(now));
	files_[key] = std::move(record);
	Touch(key);
	return true;
}

bool Store::Remove(const std::string &key) {
	if (!files_.erase(key))
		return false;
	Touch(key);
	return true;
}

bool Store::Move(const std::string &from, const std::string &to) {
	auto it = files_.find(from);
	if (it == files_.end())
		return false;
	JValue record = std::move(it->second);
	files_.erase(it);
	files_[to] = std::move(record);
	auto late = late_.find(from);
	if (late != late_.end()) {
		std::vector<StrikeLine> lines = std::move(late->second);
		late_.erase(late);
		late_[to] = std::move(lines);
	}
	Touch(from);
	Touch(to);
	return true;
}

std::vector<std::string> Store::Keys() const {
	std::vector<std::string> out;
	for (const auto &f : files_)
		out.push_back(f.first);
	return out;
}

bool Store::ReplaceWith(const std::string &text) {
	std::wstring dir = path_.substr(0, path_.find_last_of(L"\\/"));
	std::wstring tmp = path_ + L"." + std::to_wstring(GetCurrentProcessId()) + L".tmp";
	HANDLE h = CreateFileW(tmp.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
	if (h == INVALID_HANDLE_VALUE && GetLastError() == ERROR_PATH_NOT_FOUND) {
		SHCreateDirectoryExW(nullptr, dir.c_str(), nullptr);
		h = CreateFileW(tmp.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_ALWAYS, FILE_ATTRIBUTE_NORMAL, nullptr);
	}
	if (h == INVALID_HANDLE_VALUE) {
		Log(L"ERROR save: could not create " + tmp + L", code " + std::to_wstring(GetLastError()));
		return false;
	}
	DWORD done = 0;
	bool ok = WriteFile(h, text.data(), (DWORD)text.size(), &done, nullptr) && done == text.size();
	ok = FlushFileBuffers(h) && ok;
	CloseHandle(h);
	if (ok) {
		ok = false;
		for (int attempt = 0; attempt < 5 && !ok; ++attempt) {
			ok = MoveFileExW(tmp.c_str(), path_.c_str(), MOVEFILE_REPLACE_EXISTING | MOVEFILE_WRITE_THROUGH) != 0;
			if (!ok)
				Sleep(30);
		}
	}
	if (!ok) {
		Log(L"ERROR save: could not replace " + path_ + L", code " + std::to_wstring(GetLastError()));
		DeleteFileW(tmp.c_str());
	}
	return ok;
}

// Notepad++ is closing and the strike file can't take this session's changes:
// write them to a file of their own, strikelines.json.unsaved-<stamp>-<pid>,
// never over an existing one.
void Store::KeepUnsaved(const std::map<std::string, JValue> &files, const std::vector<std::pair<std::string, JValue>> &top,
                        const wchar_t *why) {
	JValue root;
	root.kind = JValue::Object;
	JValue list;
	list.kind = JValue::Object;
	for (const auto &f : files)
		list.members.emplace_back(f.first, f.second);
	root.members = top;
	root.Set("files", std::move(list));
	std::string text = WriteStoreJson(root);
	std::wstring base = path_ + L".unsaved-" + Stamp(true) + L"-" + std::to_wstring(GetCurrentProcessId());
	std::wstring keep = base;
	HANDLE h = INVALID_HANDLE_VALUE;
	for (int k = 2; k < 100; ++k) {
		h = CreateFileW(keep.c_str(), GENERIC_WRITE, 0, nullptr, CREATE_NEW, FILE_ATTRIBUTE_NORMAL, nullptr);
		if (h != INVALID_HANDLE_VALUE || GetLastError() != ERROR_FILE_EXISTS)
			break;
		keep = base + L"-" + std::to_wstring(k);
	}
	if (h == INVALID_HANDLE_VALUE) {
		Log(std::wstring(L"ERROR ") + why + L"; this session's strikes could not be kept either, code " +
		    std::to_wstring(GetLastError()));
		return;
	}
	DWORD done = 0;
	bool ok = WriteFile(h, text.data(), (DWORD)text.size(), &done, nullptr) && done == text.size();
	ok = FlushFileBuffers(h) && ok;
	CloseHandle(h);
	if (ok)
		Log(std::wstring(L"ERROR ") + why + L"; this session's strikes are in " + keep);
	else
		Log(std::wstring(L"ERROR ") + why + L"; writing " + keep + L" failed too, code " + std::to_wstring(GetLastError()));
}

Store::WriteResult Store::Write(bool final) {
	if (touched_.empty())
		return WriteResult::Nothing;
	if (!loaded_) {
		// The saved strikes were never read: writing could drop them.
		if (final)
			KeepUnsaved(files_, top_, L"the strike file could not be read at exit");
		return WriteResult::Failed;
	}
	if (!Lock(final ? 5000 : 2000)) {
		Log(L"save: another Notepad++ is writing the strike file; trying again later");
		if (final)
			KeepUnsaved(files_, top_, L"another Notepad++ held the strike file at exit");
		return WriteResult::Busy;
	}
	std::map<std::string, JValue> files;
	std::vector<std::pair<std::string, JValue>> top;
	ReadResult r = ReadResult::Failed;
	for (int attempt = 0; attempt < 5; ++attempt) {
		r = ReadFileInto(files, top);
		if (r != ReadResult::Failed)
			break;
		Sleep(30);
	}
	if (r == ReadResult::Failed) {
		// Writing now could drop what another Notepad++ saved: keep the changes.
		Unlock();
		if (final)
			KeepUnsaved(files_, top_, L"the strike file could not be read at exit");
		return WriteResult::Failed;
	}
	if (r == ReadResult::Ok) {
		for (const auto &key : touched_) {
			auto mine = files_.find(key);
			if (mine != files_.end())
				files[key] = mine->second;
			else
				files.erase(key);
		}
	} else {  // missing, or damaged and set aside: this session's copy is all there is
		files = files_;
		top = top_;
	}
	bool hasVersion = false;
	for (const auto &m : top)
		hasVersion = hasVersion || m.first == "version";
	if (!hasVersion)
		top.emplace_back("version", NumberValue(1));

	JValue root;
	root.kind = JValue::Object;
	JValue list;
	list.kind = JValue::Object;
	for (const auto &f : files)
		list.members.emplace_back(f.first, f.second);
	root.members = top;
	root.Set("files", std::move(list));
	bool ok = ReplaceWith(WriteStoreJson(root));
	Unlock();
	if (!ok) {
		if (final)
			KeepUnsaved(files, top, L"the strike file could not be replaced at exit");
		return WriteResult::Failed;
	}
	files_.swap(files);
	top_.swap(top);
	touched_.clear();
	return WriteResult::Written;
}
