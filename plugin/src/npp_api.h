// StrikeLines: a strike-through column for Notepad++
// Copyright (c) 2026 dariusoh
// Released under the MIT License (see LICENSE).
//
// The few Notepad++ and Scintilla declarations this plugin uses, written out
// here so the plugin builds on its own. Values match Notepad++ 8.3 and later
// (64-bit positions in SCNotification).
#pragma once

#include <windows.h>
#include <cstddef>
#include <cstdint>

// ---- plugin interface --------------------------------------------------------
struct NppData {
	HWND _nppHandle;
	HWND _scintillaMainHandle;
	HWND _scintillaSecondHandle;
};

typedef void(__cdecl *PFUNCPLUGINCMD)();

struct ShortcutKey {
	bool _isCtrl;
	bool _isAlt;
	bool _isShift;
	UCHAR _key;
};

const int menuItemSize = 64;

struct FuncItem {
	wchar_t _itemName[menuItemSize];
	PFUNCPLUGINCMD _pFunc;
	int _cmdID;
	bool _init2Check;
	ShortcutKey *_pShKey;
};

// ---- Scintilla notification --------------------------------------------------
typedef ptrdiff_t Sci_Position;
typedef uintptr_t uptr_t;
typedef intptr_t sptr_t;

struct Sci_NotifyHeader {
	void *hwndFrom;
	uptr_t idFrom;
	unsigned int code;
};

struct SCNotification {
	Sci_NotifyHeader nmhdr;
	Sci_Position position;
	int ch;
	int modifiers;
	int modificationType;
	const char *text;
	Sci_Position length;
	Sci_Position linesAdded;
	int message;
	uptr_t wParam;
	sptr_t lParam;
	Sci_Position line;
	int foldLevelNow;
	int foldLevelPrev;
	int margin;
	int listType;
	int x;
	int y;
	int token;
	Sci_Position annotationLinesAdded;
	int updated;
	int listCompletionMethod;
	int characterSource;
};

typedef sptr_t(__cdecl *SciFnDirect)(sptr_t ptr, unsigned int msg, uptr_t wParam, sptr_t lParam);

// ---- Notepad++ messages ------------------------------------------------------
const UINT NPPMSG = WM_USER + 1000;
const UINT NPPM_GETCURRENTSCINTILLA = NPPMSG + 4;
const UINT NPPM_GETNBOPENFILES = NPPMSG + 7;
const UINT NPPM_GETCURRENTDOCINDEX = NPPMSG + 23;
const UINT NPPM_GETPLUGINSCONFIGDIR = NPPMSG + 46;
const UINT NPPM_GETNPPVERSION = NPPMSG + 50;
const UINT NPPM_GETFULLPATHFROMBUFFERID = NPPMSG + 58;
const UINT NPPM_GETBUFFERIDFROMPOS = NPPMSG + 59;
const UINT NPPM_GETCURRENTBUFFERID = NPPMSG + 60;
const UINT NPPM_ALLOCATEMARKER = NPPMSG + 82;
const UINT NPPM_GETCURRENTVIEW = NPPMSG + 88;
const UINT NPPM_GETPLUGINHOMEPATH = NPPMSG + 97;
const UINT NPPM_ALLOCATEINDICATOR = NPPMSG + 113;
const UINT NPPM_GETNPPSETTINGSDIRPATH = NPPMSG + 119;

const int MAIN_VIEW = 0;
const int SUB_VIEW = 1;
const int PRIMARY_VIEW = 1;   // NPPM_GETNBOPENFILES
const int SECOND_VIEW = 2;

// ---- Notepad++ notifications (idFrom = buffer ID) ----------------------------
const unsigned int NPPN_FIRST = 1000;
const unsigned int NPPN_READY = NPPN_FIRST + 1;
const unsigned int NPPN_FILEBEFORECLOSE = NPPN_FIRST + 3;
const unsigned int NPPN_FILECLOSED = NPPN_FIRST + 5;
const unsigned int NPPN_FILESAVED = NPPN_FIRST + 8;
const unsigned int NPPN_SHUTDOWN = NPPN_FIRST + 9;
const unsigned int NPPN_BEFORESHUTDOWN = NPPN_FIRST + 19;
const unsigned int NPPN_CANCELSHUTDOWN = NPPN_FIRST + 20;
const unsigned int NPPN_FILERENAMED = NPPN_FIRST + 23;

// ---- Scintilla messages ------------------------------------------------------
const unsigned int SCI_GETLENGTH = 2006;
const unsigned int SCI_GETCURRENTPOS = 2008;
const unsigned int SCI_MARKERDEFINE = 2040;
const unsigned int SCI_MARKERSETFORE = 2041;
const unsigned int SCI_MARKERSETBACK = 2042;
const unsigned int SCI_MARKERADD = 2043;
const unsigned int SCI_MARKERDELETE = 2044;
const unsigned int SCI_MARKERDELETEALL = 2045;
const unsigned int SCI_MARKERGET = 2046;
const unsigned int SCI_MARKERNEXT = 2047;
const unsigned int SCI_INDICSETSTYLE = 2080;
const unsigned int SCI_INDICSETFORE = 2082;
const unsigned int SCI_GETLINEINDENTPOSITION = 2128;
const unsigned int SCI_GETLINEENDPOSITION = 2136;
const unsigned int SCI_GETLINECOUNT = 2154;
const unsigned int SCI_LINEFROMPOSITION = 2166;
const unsigned int SCI_POSITIONFROMLINE = 2167;
const unsigned int SCI_GETDIRECTFUNCTION = 2184;
const unsigned int SCI_GETDIRECTPOINTER = 2185;
const unsigned int SCI_SETMARGINTYPEN = 2240;
const unsigned int SCI_GETMARGINTYPEN = 2241;
const unsigned int SCI_SETMARGINWIDTHN = 2242;
const unsigned int SCI_GETMARGINWIDTHN = 2243;
const unsigned int SCI_SETMARGINMASKN = 2244;
const unsigned int SCI_GETMARGINMASKN = 2245;
const unsigned int SCI_SETMARGINSENSITIVEN = 2246;
const unsigned int SCI_GETMARGINSENSITIVEN = 2247;
const unsigned int SCI_SETMARGINBACKN = 2250;
const unsigned int SCI_GETMARGINBACKN = 2251;
const unsigned int SCI_SETMARGINS = 2252;
const unsigned int SCI_GETMARGINS = 2253;
const unsigned int SCI_TEXTWIDTH = 2276;
const unsigned int SCI_SETINDICATORCURRENT = 2500;
const unsigned int SCI_GETINDICATORCURRENT = 2501;
const unsigned int SCI_INDICATORFILLRANGE = 2504;
const unsigned int SCI_INDICATORCLEARRANGE = 2505;
const unsigned int SCI_INDICSETUNDER = 2510;
const unsigned int SCI_GETSELECTIONS = 2570;
const unsigned int SCI_GETSELECTIONNSTART = 2585;
const unsigned int SCI_GETSELECTIONNEND = 2587;
const unsigned int SCI_MARKERSYMBOLDEFINED = 2529;
const unsigned int SCI_GETRANGEPOINTER = 2643;
const unsigned int SCI_INDICSETSTROKEWIDTH = 2751;

const int SC_MARK_MINUS = 7;
const int SC_MARGIN_SYMBOL = 0;
const int SC_MARGIN_COLOUR = 6;
const int INDIC_STRIKE = 4;
const int INDIC_TEXTFORE = 17;
const int STYLE_LINENUMBER = 33;

// ---- Scintilla notifications -------------------------------------------------
const unsigned int SCN_UPDATEUI = 2007;
const unsigned int SCN_MODIFIED = 2008;
const unsigned int SCN_MARGINCLICK = 2010;
const unsigned int SCN_ZOOM = 2018;

const int SC_MOD_INSERTTEXT = 0x1;
const int SC_MOD_DELETETEXT = 0x2;
