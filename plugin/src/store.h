// StrikeLines: a strike-through column for Notepad++
// Copyright (c) 2026 dariusoh
// Released under the MIT License (see LICENSE).
//
// The saved strikes: strikelines.json in the plugin settings folder, the same
// file and format the Python Script version uses:
//   {"files": {key: {"lines": [[line, "hash"], ...], "saved": unix time}}, "version": 1}
#pragma once

#include <windows.h>
#include <map>
#include <set>
#include <string>
#include <utility>
#include <vector>

// A JSON value, kept whole so members this plugin does not know are written back.
struct JValue {
	enum Kind { Null, Bool, Number, String, Array, Object };
	Kind kind = Null;
	bool boolean = false;
	std::string text;                                      // number as written, or string (UTF-8)
	std::vector<JValue> items;                             // Array
	std::vector<std::pair<std::string, JValue>> members;   // Object, in file order, names unique

	const JValue *Get(const std::string &name) const;
	void Set(const std::string &name, JValue value);
};

bool ParseJson(const std::string &in, JValue &out, std::string &error);
std::string WriteStoreJson(const JValue &root);

struct StrikeLine {
	long long line;
	std::string hash;
	bool operator==(const StrikeLine &o) const { return line == o.line && hash == o.hash; }
};

std::string ToUtf8(const std::wstring &s);
std::wstring FromUtf8(const std::string &s);

// Log file next to the store (kept under 200 KB). Never throws.
void LogSetPath(const std::wstring &path);
void Log(const std::wstring &line);

class Store {
public:
	enum class WriteResult { Nothing, Written, Busy, Failed };

	// path = full path of strikelines.json. Creates the cross-process lock.
	void Open(const std::wstring &path);
	void Close();
	// Read the file. A file that is not valid JSON is renamed to .bad-<stamp>
	// and the store starts empty. If the file can't be read at all, Loaded()
	// stays false and nothing is written to it until LateLoad succeeds.
	void Load();
	bool Loaded() const { return loaded_; }
	// After a failed Load: read the file again and merge this session's records
	// into it (a line struck in either one stays struck). True once loaded.
	bool LateLoad();
	// After LateLoad: the lines the file held for key, which had a record made
	// this session too (false if it had none). An empty list: nothing was saved.
	bool LateLines(const std::string &key, std::vector<StrikeLine> &out) const;

	std::vector<StrikeLine> Get(const std::string &key) const;
	bool HasLines(const std::string &key) const;
	// Replace key's lines (an empty list removes the key). True if it changed.
	bool Put(const std::string &key, const std::vector<StrikeLine> &lines, long long now);
	bool Remove(const std::string &key);
	bool Move(const std::string &from, const std::string &to);
	std::vector<std::string> Keys() const;
	bool Pending() const { return !touched_.empty(); }
	const std::wstring &Path() const { return path_; }

	// Merge the keys changed here into the file as it is now and replace it.
	// final: Notepad++ is closing (waits longer; if the file can't be locked,
	// read or replaced, keeps the changes in strikelines.json.unsaved-<stamp>-<pid>).
	WriteResult Write(bool final);

private:
	enum class ReadResult { Ok, Missing, Corrupt, Failed };
	ReadResult ReadFileInto(std::map<std::string, JValue> &files, std::vector<std::pair<std::string, JValue>> &top);
	bool Lock(DWORD timeoutMs);
	void Unlock();
	bool ReplaceWith(const std::string &text);
	void KeepUnsaved(const std::map<std::string, JValue> &files, const std::vector<std::pair<std::string, JValue>> &top,
	                 const wchar_t *why);
	void Touch(const std::string &key) { touched_.insert(key); }

	std::wstring path_;
	std::wstring mutexName_;
	HANDLE mutex_ = nullptr;
	bool loaded_ = false;                                    // the file was read (or absent) at least once
	std::map<std::string, JValue> files_;                   // key -> record
	std::vector<std::pair<std::string, JValue>> top_;        // other top-level members
	std::set<std::string> touched_;                          // keys changed since the last write
	std::map<std::string, std::vector<StrikeLine>> late_;   // see LateLines
};
