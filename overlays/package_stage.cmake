# Load a private copy alongside the pinned ExternalProject module so its
# relative includes and the original source/patch verification remain intact.
set(_ci_ep "${CMAKE_CURRENT_BINARY_DIR}/cmake/Modules/ExternalProject.cmake")
set(_ci_probe "${CMAKE_CURRENT_LIST_DIR}/../scripts/package_stage.py")
file(READ "${_ci_ep}" _ci_source)
set(_ci_anchor "  # Wrap with log script?")
string(FIND "${_ci_source}" "${_ci_anchor}" _ci_index)
if(_ci_index GREATER -1 AND EXISTS "${_ci_probe}" AND CMAKE_HOST_SYSTEM_NAME STREQUAL "Linux")
  # Insert before CMake groups COMMAND continuations into its log script.
  # Empty steps must remain empty. Do not touch stamps, pools or dependencies.
  set(_ci_hook [=[
  if(command AND CMAKE_CURRENT_SOURCE_DIR MATCHES "/packages$"
      AND name MATCHES "^[A-Za-z0-9_][A-Za-z0-9_.+-]*$"
      AND step MATCHES "^(configure|build|install|download|extract|patch)$")
    set(_ci_prefix "python3;-B;-S;@_ci_probe@;${name};${step}")
    string(REPLACE ";COMMAND;" ";COMMAND;${_ci_prefix};" command "${command}")
    set(command "${_ci_prefix};${command}")
  endif()
]=])
  string(CONFIGURE "${_ci_hook}" _ci_hook @ONLY)
  string(REPLACE "${_ci_anchor}" "${_ci_hook}${_ci_anchor}" _ci_source "${_ci_source}")
  set(_ci_copy "${CMAKE_CURRENT_BINARY_DIR}/cmake/Modules/ExternalProject-stage.cmake")
  set(_ci_old "")
  if(EXISTS "${_ci_copy}")
    file(READ "${_ci_copy}" _ci_old)
  endif()
  if(NOT _ci_source STREQUAL _ci_old)
    file(WRITE "${_ci_copy}" "${_ci_source}")
  endif()
  set(_ci_ep "${_ci_copy}")
else()
  message(STATUS "Package stage probes unavailable")
endif()
include("${_ci_ep}")
unset(_ci_old)
unset(_ci_source)
