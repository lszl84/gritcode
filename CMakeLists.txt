cmake_minimum_required(VERSION 3.28 FATAL_ERROR)

# Minimum macOS version (ignored elsewhere). Must precede project(). Left
# unset it defaults to the build machine's OS, so building with the macOS 26
# SDK (needed for the Tahoe look) would lock out macOS 14/15. FORCE only when
# empty: a cached "" would otherwise win, and an explicit choice still does.
if(NOT CMAKE_OSX_DEPLOYMENT_TARGET)
    set(CMAKE_OSX_DEPLOYMENT_TARGET "14.0" CACHE STRING "Minimum macOS version" FORCE)
endif()

project(gritcode VERSION 0.8.0 LANGUAGES C CXX)

# Human-facing version string (used for packaging, bundle metadata, etc.)
set(GRITCODE_VERSION "${PROJECT_VERSION}")

include(FetchContent)

set(CMAKE_CXX_STANDARD 20)
# No C++ modules here; scanning for them needs clang-scan-deps, which Ubuntu's
# clang package doesn't bring.
set(CMAKE_CXX_SCAN_FOR_MODULES OFF)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_EXPORT_COMPILE_COMMANDS ON)

# ---- nlohmann/json (always FetchContent) ----
message(STATUS "Fetching nlohmann/json...")
set(JSON_BuildTests OFF CACHE INTERNAL "")
FetchContent_Declare(
    nlohmann_json
    GIT_REPOSITORY https://github.com/nlohmann/json.git
    GIT_TAG v3.11.3
    GIT_SHALLOW ON
)
FetchContent_MakeAvailable(nlohmann_json)

# ---- wxWidgets ----
# macOS: always build static from source — portable .app with no Homebrew dep.
# Linux: try system package first, fall back to FetchContent.
# Windows: no system package — the FetchContent fallback builds the MSW port
# static (vcpkg's wxwidgets port is not required).
if(APPLE)
    message(STATUS "macOS: building wxWidgets from source (static)")
    set(CMAKE_POLICY_VERSION_MINIMUM 3.5 CACHE STRING "" FORCE)
    set(wxBUILD_SHARED OFF)
    FetchContent_Declare(
        wxWidgets
        GIT_REPOSITORY https://github.com/wxWidgets/wxWidgets.git
        GIT_TAG v3.2.8
        GIT_SHALLOW ON
        EXCLUDE_FROM_ALL
    )
    FetchContent_MakeAvailable(wxWidgets)
    set(WX_LIBS wxcore)
else()
    find_package(wxWidgets QUIET COMPONENTS core base)
    if(NOT wxWidgets_FOUND)
        message(STATUS "wxWidgets not found — building from source (FetchContent)")
        set(CMAKE_POLICY_VERSION_MINIMUM 3.5 CACHE STRING "" FORCE)
        set(wxBUILD_SHARED OFF)
        FetchContent_Declare(
            wxWidgets
            GIT_REPOSITORY https://github.com/wxWidgets/wxWidgets.git
            GIT_TAG v3.2.8
            GIT_SHALLOW ON
            EXCLUDE_FROM_ALL
        )
        FetchContent_MakeAvailable(wxWidgets)
        set(WX_LIBS wxcore)
    else()
        message(STATUS "Using system wxWidgets ${wxWidgets_VERSION_STRING}")
        include(${wxWidgets_USE_FILE})
        set(WX_LIBS ${wxWidgets_LIBRARIES})
    endif()
endif()

# libcurl backs StreamingWebRequest. We use it directly — wxnet/wxWebRequest
# is no longer linked.
find_package(CURL REQUIRED)

# SQLite FTS5 backs the cross-project memory index (memory.cpp).
# macOS ships SQLite in the SDK and Windows gets it from vcpkg — both provide a
# CMake config (find_package). Linux uses pkg-config.
if(APPLE OR WIN32)
    find_package(SQLite3 REQUIRED)
    set(SQLITE_LIB SQLite::SQLite3)
else()
    find_package(PkgConfig REQUIRED)
    pkg_check_modules(SQLITE3 REQUIRED IMPORTED_TARGET sqlite3)
    set(SQLITE_LIB PkgConfig::SQLITE3)
endif()

# ---- tree-sitter (editor syntax highlighting) ----
# Core runtime plus ten grammars. The grammars are compiled into a small
# static library below; their repos are fetched for the generated sources only.
set(BUILD_SHARED_LIBS OFF CACHE BOOL "" FORCE)
# tree-sitter's CMake installs its headers + static lib unconditionally; without
# EXCLUDE_FROM_ALL those install rules leak into our .deb/.dmg
# (include/tree_sitter/api.h, lib/libtree-sitter.a, lib/pkgconfig/...).
# EXCLUDE_FROM_ALL keeps the dependency out of the parent install script, the
# same way the wxWidgets fetch above avoids polluting the package.
FetchContent_Declare(
    tree_sitter
    GIT_REPOSITORY https://github.com/tree-sitter/tree-sitter.git
    GIT_TAG v0.25.7
    GIT_SHALLOW ON
    SOURCE_SUBDIR lib
    EXCLUDE_FROM_ALL
)
FetchContent_MakeAvailable(tree_sitter)

FetchContent_Declare(
    ts_python
    GIT_REPOSITORY https://github.com/tree-sitter/tree-sitter-python.git
    GIT_TAG v0.23.6
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
FetchContent_Declare(
    ts_html
    GIT_REPOSITORY https://github.com/tree-sitter/tree-sitter-html.git
    GIT_TAG v0.23.2
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
FetchContent_Declare(
    ts_css
    GIT_REPOSITORY https://github.com/tree-sitter/tree-sitter-css.git
    GIT_TAG v0.23.2
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
FetchContent_Declare(
    ts_javascript
    GIT_REPOSITORY https://github.com/tree-sitter/tree-sitter-javascript.git
    GIT_TAG v0.23.1
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
FetchContent_Declare(
    ts_markdown
    GIT_REPOSITORY https://github.com/tree-sitter-grammars/tree-sitter-markdown.git
    GIT_TAG v0.3.2
    GIT_SHALLOW ON
)
FetchContent_Declare(
    ts_c
    GIT_REPOSITORY https://github.com/tree-sitter/tree-sitter-c.git
    GIT_TAG v0.24.2
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
FetchContent_Declare(
    ts_cpp
    GIT_REPOSITORY https://github.com/tree-sitter/tree-sitter-cpp.git
    GIT_TAG v0.23.4
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
FetchContent_Declare(
    ts_cmake
    GIT_REPOSITORY https://github.com/uyha/tree-sitter-cmake.git
    GIT_TAG v0.7.5
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
# src/ has no CMakeLists.txt, so SOURCE_SUBDIR src makes this download-only:
# the grammar's own CMake (which tries to regenerate parser.c via the
# tree-sitter CLI, not installed in CI) is never run. We compile its sources
# directly into syntax_grammars.
FetchContent_Declare(
    ts_yaml
    GIT_REPOSITORY https://github.com/tree-sitter-grammars/tree-sitter-yaml.git
    GIT_TAG v0.7.2
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
# src/ has no CMakeLists.txt, so SOURCE_SUBDIR src makes this download-only:
# the grammar's own CMake (which defines a `ts-test` target that clashes with
# tree-sitter-yaml's) is never added to the build. We only need its sources.
FetchContent_Declare(
    ts_dotenv
    GIT_REPOSITORY https://github.com/pnx/tree-sitter-dotenv.git
    GIT_TAG v1.1.2
    GIT_SHALLOW ON
    SOURCE_SUBDIR src
)
FetchContent_MakeAvailable(ts_python ts_html ts_css ts_javascript ts_markdown ts_c ts_cpp ts_cmake ts_yaml ts_dotenv)

set(SYNTAX_GRAMMAR_SOURCES
    ${ts_python_SOURCE_DIR}/src/parser.c
    ${ts_python_SOURCE_DIR}/src/scanner.c
    ${ts_html_SOURCE_DIR}/src/parser.c
    ${ts_html_SOURCE_DIR}/src/scanner.c
    ${ts_css_SOURCE_DIR}/src/parser.c
    ${ts_css_SOURCE_DIR}/src/scanner.c
    ${ts_javascript_SOURCE_DIR}/src/parser.c
    ${ts_javascript_SOURCE_DIR}/src/scanner.c
    ${ts_markdown_SOURCE_DIR}/tree-sitter-markdown/src/parser.c
    ${ts_markdown_SOURCE_DIR}/tree-sitter-markdown/src/scanner.c
    ${ts_markdown_SOURCE_DIR}/tree-sitter-markdown-inline/src/parser.c
    ${ts_markdown_SOURCE_DIR}/tree-sitter-markdown-inline/src/scanner.c
    ${ts_c_SOURCE_DIR}/src/parser.c
    ${ts_cpp_SOURCE_DIR}/src/parser.c
    ${ts_cpp_SOURCE_DIR}/src/scanner.c
    ${ts_cmake_SOURCE_DIR}/src/parser.c
    ${ts_cmake_SOURCE_DIR}/src/scanner.c
    ${ts_yaml_SOURCE_DIR}/src/parser.c
    ${ts_yaml_SOURCE_DIR}/src/scanner.c
    ${ts_dotenv_SOURCE_DIR}/src/parser.c
    ${ts_dotenv_SOURCE_DIR}/src/scanner.c
)
add_library(syntax_grammars STATIC ${SYNTAX_GRAMMAR_SOURCES})
target_include_directories(syntax_grammars PRIVATE
    ${ts_python_SOURCE_DIR}/src
    ${ts_html_SOURCE_DIR}/src
    ${ts_css_SOURCE_DIR}/src
    ${ts_javascript_SOURCE_DIR}/src
    ${ts_markdown_SOURCE_DIR}/tree-sitter-markdown/src
    ${ts_markdown_SOURCE_DIR}/tree-sitter-markdown-inline/src
    ${ts_c_SOURCE_DIR}/src
    ${ts_cpp_SOURCE_DIR}/src
    ${ts_cmake_SOURCE_DIR}/src
    ${ts_yaml_SOURCE_DIR}/src
    ${ts_dotenv_SOURCE_DIR}/src
)
# Generated parsers intentionally trip warnings we can't fix; silence them.
if(MSVC)
    target_compile_options(syntax_grammars PRIVATE /w)
else()
    target_compile_options(syntax_grammars PRIVATE -w)
endif()
set_target_properties(syntax_grammars PROPERTIES
    C_STANDARD 11
    POSITION_INDEPENDENT_CODE ON
)

# ---- Sources ----
set(SRCS
    src/main.cpp
    src/chat_frame.cpp
    src/claude_agent.cpp
    src/chat_canvas.cpp
    src/md_parser.cpp
    src/inline_parser.cpp
    src/tools.cpp
    src/mcp_server.cpp
    src/mcp_stdio.cpp
    src/memory.cpp
    src/mistral.cpp
    src/local_models.cpp
    src/session_store.cpp
    src/image_store.cpp
    src/model_images.cpp
    src/syntax.cpp
    src/omarchy_theme.cpp
    src/hyprland.cpp
    src/debug_window.cpp
    src/shell_env.cpp
    src/preferences.cpp
    src/settings_dialog.cpp
    src/project_brief.cpp
    src/streaming_web_request.cpp
    src/run_config_store.cpp
    src/thread_list.cpp
)

# macOS-only Objective-C++: native styling; see src/mac_style.h, and
# opening another instance, see src/mac_instance.h.
if(APPLE)
    enable_language(OBJCXX)
    list(APPEND SRCS src/mac_style.mm src/mac_instance.mm)
    set_source_files_properties(src/mac_style.mm src/mac_instance.mm
        PROPERTIES COMPILE_OPTIONS "-fobjc-arc")
endif()

# Windows resource file (icon + wx standard resources) and the app manifest
# (per-monitor-v2 DPI awareness), merged by the linker into the .exe.
if(WIN32)
    set(GRITCODE_RC ${CMAKE_CURRENT_SOURCE_DIR}/packaging/gritcode.rc)
    set(GRITCODE_MANIFEST ${CMAKE_CURRENT_SOURCE_DIR}/packaging/gritcode.manifest)
endif()

if(APPLE)
    # Copy each asset SVG into Contents/Resources/icons inside the .app bundle.
    # wxStandardPaths::GetResourcesDir() resolves to that path on macOS, so the
    # runtime asset loader works without any extra logic.
    file(GLOB ASSET_ICON_FILES "${CMAKE_SOURCE_DIR}/assets/icons/*.svg")
    set_source_files_properties(${ASSET_ICON_FILES} PROPERTIES
        MACOSX_PACKAGE_LOCATION "Resources/icons"
    )

    # Compile the app icon from the iconset into a single .icns at build time.
    set(GRITCODE_ICNS ${CMAKE_CURRENT_BINARY_DIR}/gritcode.icns)
    file(GLOB GRITCODE_ICONSET_PNGS
         ${CMAKE_CURRENT_SOURCE_DIR}/packaging/gritcode.iconset/*.png)
    add_custom_command(
        OUTPUT ${GRITCODE_ICNS}
        COMMAND iconutil -c icns
                ${CMAKE_CURRENT_SOURCE_DIR}/packaging/gritcode.iconset
                -o ${GRITCODE_ICNS}
        DEPENDS ${GRITCODE_ICONSET_PNGS}
        COMMENT "Generating gritcode.icns")
    set_source_files_properties(${GRITCODE_ICNS} PROPERTIES
        MACOSX_PACKAGE_LOCATION Resources)

    add_executable(gritcode MACOSX_BUNDLE ${SRCS} ${ASSET_ICON_FILES} ${GRITCODE_ICNS})

    set_target_properties(gritcode PROPERTIES
        MACOSX_BUNDLE_BUNDLE_NAME       "gritcode"
        MACOSX_BUNDLE_GUI_IDENTIFIER    "com.gritcode.app"
        MACOSX_BUNDLE_BUNDLE_VERSION    "${GRITCODE_VERSION}"
        MACOSX_BUNDLE_SHORT_VERSION_STRING "${GRITCODE_VERSION}"
        MACOSX_BUNDLE_COPYRIGHT         "Copyright (c) Gritcode contributors"
        MACOSX_BUNDLE_ICON_FILE         "gritcode.icns"
    )
elseif(WIN32)
    # WIN32 => GUI subsystem (no console window). The .rc embeds the app icon;
    # the .manifest declares per-monitor-v2 DPI awareness (merged by the
    # linker with its default common-controls-v6 manifest).
    add_executable(gritcode WIN32 ${SRCS} ${GRITCODE_RC} ${GRITCODE_MANIFEST})
    # Let the resource compiler find gritcode.ico referenced from gritcode.rc.
    target_include_directories(gritcode PRIVATE ${CMAKE_CURRENT_SOURCE_DIR}/packaging)
else()
    add_executable(gritcode ${SRCS})
endif()

target_link_libraries(gritcode PRIVATE
    ${WX_LIBS}
    nlohmann_json::nlohmann_json
    CURL::libcurl
    ${SQLITE_LIB}
    tree-sitter
    syntax_grammars
)

# tree-sitter's own CMake keeps its public include dir private; expose api.h
# to the syntax highlighting module manually.
target_include_directories(gritcode PRIVATE ${tree_sitter_SOURCE_DIR}/lib/include)

# On GTK builds we touch GtkSettings directly to disable theme animations on
# the canvas. This is the smallest GTK dep we can take.
if(UNIX AND NOT APPLE)
    pkg_check_modules(GTK3 REQUIRED gtk+-3.0)
    target_include_directories(gritcode PRIVATE ${GTK3_INCLUDE_DIRS})
    target_link_libraries(gritcode PRIVATE ${GTK3_LIBRARIES})

    # libsecret backs the API-key keyring fallback when wxUSE_SECRETSTORE is 0
    # (the system wx package on Ubuntu 24.04 is built without it).
    pkg_check_modules(LIBSECRET REQUIRED libsecret-1)
    target_include_directories(gritcode PRIVATE ${LIBSECRET_INCLUDE_DIRS})
    target_link_libraries(gritcode PRIVATE ${LIBSECRET_LIBRARIES})
endif()

if(MSVC)
    target_compile_options(gritcode PRIVATE /W3 /utf-8 /EHsc)
else()
    target_compile_options(gritcode PRIVATE -Wall -Wextra -Wno-unused-parameter)
endif()

# Source-tree asset path baked in for dev builds. At runtime the loader prefers
# wxStandardPaths::GetResourcesDir() (which derives <prefix>/share/gritcode
# from the executable's actual location) and falls back to this if that path
# isn't populated — i.e., when running straight out of the build tree.
target_compile_definitions(gritcode PRIVATE
    GRITCODE_ASSETS_DIR="${CMAKE_SOURCE_DIR}/assets"
)

include(GNUInstallDirs)

# ---- Install rules ----
# POSIX layout:
#   <prefix>/bin/gritcode
#   <prefix>/share/gritcode/icons/*.svg                       (toolbar SVGs)
#   <prefix>/share/applications/gritcode.desktop              (launcher)
#   <prefix>/share/icons/hicolor/scalable/apps/gritcode.svg   (app icon)
install(TARGETS gritcode
    RUNTIME DESTINATION ${CMAKE_INSTALL_BINDIR}
    BUNDLE  DESTINATION .
)

if(UNIX AND NOT APPLE)
    install(DIRECTORY assets/icons
        DESTINATION ${CMAKE_INSTALL_DATADIR}/gritcode
        FILES_MATCHING PATTERN "*.svg"
    )
    install(FILES packaging/gritcode.desktop
        DESTINATION ${CMAKE_INSTALL_DATADIR}/applications
    )
    install(FILES packaging/gritcode.metainfo.xml
        DESTINATION ${CMAKE_INSTALL_DATADIR}/metainfo
    )
    install(FILES packaging/gritcode.svg
        DESTINATION ${CMAKE_INSTALL_DATADIR}/icons/hicolor/scalable/apps
    )
    # NOTE: the hicolor index.theme (which GTK icon loaders require before they
    # index a theme dir) is created-if-missing at install time by
    # packaging/debian/postinst. It must NOT ship inside the package — the
    # system's hicolor-icon-theme already owns /usr/share/icons/hicolor/
    # index.theme, and installing our own would clash with it.
endif()

if(WIN32)
    # Assets live next to the executable: wxStandardPaths::GetResourcesDir()
    # returns the exe's directory, and the loader looks for <exe>/icons/*.svg.
    # (DESTINATION is bin/, not bin/icons — install(DIRECTORY) appends the
    # source's last component, so this yields bin/icons/*.svg.)
    install(DIRECTORY assets/icons
        DESTINATION ${CMAKE_INSTALL_BINDIR}
        FILES_MATCHING PATTERN "*.svg"
    )
    # curl has no system CA store on Windows; the app reads cacert.pem from
    # beside the executable (src/streaming_web_request.cpp, src/chat_frame.cpp).
    install(FILES packaging/cacert.pem
        DESTINATION ${CMAKE_INSTALL_BINDIR}
    )
    # Bundle the MSVC runtime (vcruntime140.dll, vcruntime140_1.dll,
    # msvcp140.dll) app-locally: the exe is built with /MD and silently fails
    # to load on machines without the VC++ redistributable. VCToolsRedistDir
    # is set by the VS developer environment in CI before cmake configure.
    if(MSVC AND DEFINED ENV{VCToolsRedistDir})
        file(GLOB _crt_dlls "$ENV{VCToolsRedistDir}/x64/Microsoft.VC*.CRT/*.dll")
        list(FILTER _crt_dlls EXCLUDE REGEX "DebugCRT")
        # GLOB returns backslash paths on Windows; install(FILES) generates
        # broken cmake_install.cmake from unescaped backslashes.
        file(TO_CMAKE_PATH "${_crt_dlls}" _crt_dlls)
        if(_crt_dlls)
            message(STATUS "Bundling MSVC runtime DLLs: ${_crt_dlls}")
            install(FILES ${_crt_dlls} DESTINATION ${CMAKE_INSTALL_BINDIR})
        else()
            message(STATUS "VCToolsRedistDir set but no CRT DLLs found there")
        endif()
    endif()

    # curl/sqlite3 come from vcpkg as DLLs — copy them (and their transitive
    # deps) next to the exe. VCPKG_INSTALLED_DIR / VCPKG_TARGET_TRIPLET are set
    # by the vcpkg toolchain file.
    if(VCPKG_INSTALLED_DIR AND VCPKG_TARGET_TRIPLET)
        install(CODE "
            file(GET_RUNTIME_DEPENDENCIES
                EXECUTABLES \"$<TARGET_FILE:gritcode>\"
                RESOLVED_DEPENDENCIES_VAR _grit_deps
                PRE_EXCLUDE_REGEXES \"api-ms-\" \"ext-ms-\"
                POST_EXCLUDE_REGEXES \".*[Ss]ystem32.*\"
                DIRECTORIES \"${VCPKG_INSTALLED_DIR}/${VCPKG_TARGET_TRIPLET}/bin\"
            )
            foreach(_grit_dep IN LISTS _grit_deps)
                file(INSTALL DESTINATION \"\${CMAKE_INSTALL_PREFIX}/${CMAKE_INSTALL_BINDIR}\"
                     TYPE SHARED_LIBRARY FILES \"\${_grit_dep}\")
            endforeach()
        ")
    endif()
endif()

# ---- CPack ----
set(CPACK_PACKAGE_NAME "gritcode")
set(CPACK_PACKAGE_VERSION "${GRITCODE_VERSION}")
set(CPACK_PACKAGE_VENDOR "DevMindscape")
set(CPACK_PACKAGE_DESCRIPTION_SUMMARY "Native desktop AI coding assistant")
set(CPACK_PACKAGE_HOMEPAGE_URL "https://gritcode.ai")
set(CPACK_PACKAGE_CONTACT "luke@devmindscape.com")
set(CPACK_RESOURCE_FILE_LICENSE "${CMAKE_CURRENT_SOURCE_DIR}/LICENSE")
set(CPACK_PACKAGE_INSTALL_DIRECTORY "gritcode")
set(CPACK_STRIP_FILES ON)

if(APPLE)
    set(CPACK_GENERATOR "DragNDrop")
    set(CPACK_DMG_VOLUME_NAME "gritcode")
elseif(WIN32)
    # Windows: NSIS installer (.exe). Simpler and lighter than WiX/MSI.
    set(CPACK_GENERATOR "NSIS")
    # Declare the installer DPI-aware (adds <dpiAware>true</dpiAware> to its
    # manifest). Without this Windows bitmap-scales the whole wizard on
    # displays above 100%, making it blurry/pixelated.
    set(CPACK_NSIS_MANIFEST_DPI_AWARE ON)
    # No `strip` tool on MSVC; symbols are handled by the linker.
    set(CPACK_STRIP_FILES OFF)
    set(CPACK_PACKAGE_FILE_NAME "gritcode-${GRITCODE_VERSION}-windows-x64")
    set(CPACK_NSIS_PACKAGE_NAME "gritcode")
    set(CPACK_NSIS_DISPLAY_NAME "gritcode")
    set(CPACK_NSIS_INSTALL_ROOT "$PROGRAMFILES64")
    set(CPACK_NSIS_MUI_ICON "${CMAKE_CURRENT_SOURCE_DIR}/packaging/gritcode.ico")
    set(CPACK_NSIS_MUI_UNIICON "${CMAKE_CURRENT_SOURCE_DIR}/packaging/gritcode.ico")
    # Wizard welcome/finish image. NSIS stretches it to the (DPI-scaled) image
    # control, so a 2x source (328x628 vs the recommended 164x314) stays crisp
    # on HiDPI displays instead of being upscaled from a low-res bitmap.
    set(CPACK_NSIS_MUI_WELCOMEFINISHPAGE_BITMAP
        "${CMAKE_CURRENT_SOURCE_DIR}/packaging/nsis-welcome.bmp")
    set(CPACK_NSIS_MUI_UNWELCOMEFINISHPAGE_BITMAP
        "${CMAKE_CURRENT_SOURCE_DIR}/packaging/nsis-welcome.bmp")
    set(CPACK_NSIS_ENABLE_UNINSTALL_BEFORE_INSTALL ON)
    set(CPACK_NSIS_URL_INFO_ABOUT "${CPACK_PACKAGE_HOMEPAGE_URL}")
    set(CPACK_NSIS_CONTACT "${CPACK_PACKAGE_CONTACT}")
    set(CPACK_PACKAGE_INSTALL_REGISTRY_KEY "gritcode")
else()
    # Linux: DEB only.
    set(CPACK_GENERATOR "DEB")
    set(CPACK_DEBIAN_PACKAGE_MAINTAINER "DevMindscape <luke@devmindscape.com>")
    set(CPACK_DEBIAN_PACKAGE_SECTION "devel")
    set(CPACK_DEBIAN_PACKAGE_HOMEPAGE "${CPACK_PACKAGE_HOMEPAGE_URL}")
    set(CPACK_DEBIAN_PACKAGE_SHLIBDEPS ON)
    set(CPACK_DEBIAN_PACKAGE_DESCRIPTION
        " Native desktop AI coding assistant. No browser tab, no Electron.
 Streaming markdown, multi-session history, and a one-click Play
 button that builds and runs your project without an AI roundtrip.
 .
 Lean and fast: built with C++20 and wxWidgets, a fraction of the
 size of Electron-based alternatives like OpenCode, Claude Code,
 and Codex.
 .
 Supports DeepSeek V4, Mistral 5 and free models via the Kilo Gateway.")

    # --- DEB control extras ---
    # Generate a minimal changelog at configure time.
    string(TIMESTAMP TODAY "%Y-%m-%d")
    set(CHANGELOG_FILE "${CMAKE_CURRENT_BINARY_DIR}/changelog")
    file(WRITE "${CHANGELOG_FILE}"
        "gritcode (${GRITCODE_VERSION}) unstable; urgency=medium\n\n"
        "  * Release ${GRITCODE_VERSION}\n\n"
        " -- DevMindscape <luke@devmindscape.com>  ${TODAY}\n")

    set(CPACK_DEBIAN_PACKAGE_CONTROL_EXTRA
        "${CMAKE_CURRENT_SOURCE_DIR}/packaging/debian/postinst"
        "${CMAKE_CURRENT_SOURCE_DIR}/packaging/debian/copyright"
        "${CHANGELOG_FILE}")
endif()

include(CPack)
