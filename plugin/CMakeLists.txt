cmake_minimum_required(VERSION 3.20)
project(StrikeLines LANGUAGES CXX RC)

set(CMAKE_CXX_STANDARD 17)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
# Static runtime: the DLL needs no Visual C++ redistributable on the user's PC.
set(CMAKE_MSVC_RUNTIME_LIBRARY "MultiThreaded$<$<CONFIG:Debug>:Debug>")

add_library(StrikeLines SHARED
	src/plugin.cpp
	src/store.cpp
	src/StrikeLines.rc
)

target_compile_definitions(StrikeLines PRIVATE
	UNICODE _UNICODE WIN32_LEAN_AND_MEAN NOMINMAX
	_WIN32_WINNT=0x0601 WINVER=0x0601   # Windows 7 and later
)
target_compile_options(StrikeLines PRIVATE /W4 /permissive- /utf-8 /EHsc /GS /guard:cf)
target_link_options(StrikeLines PRIVATE /DYNAMICBASE /NXCOMPAT /GUARD:CF)
target_link_libraries(StrikeLines PRIVATE user32 bcrypt shell32 shlwapi)
set_target_properties(StrikeLines PROPERTIES OUTPUT_NAME "StrikeLines" PREFIX "")
