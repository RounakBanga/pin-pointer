# Pin-Pointer native engine.
#
# Standalone (parity tests against the Python reference):
#   cmake -S kicad/engine -B build -DPP_NLOHMANN_INCLUDE=/path/to/kicad/thirdparty/nlohmann_json
#   cmake --build build && ctest --test-dir build --output-on-failure
#
# Inside the KiCad tree it is added with add_subdirectory() from eeschema/CMakeLists.txt and builds only the library.
if( CMAKE_SOURCE_DIR STREQUAL CMAKE_CURRENT_SOURCE_DIR )
    cmake_minimum_required( VERSION 3.22 )
    project( pinpointer_engine LANGUAGES CXX )
    set( CMAKE_CXX_STANDARD 20 )
    set( CMAKE_CXX_STANDARD_REQUIRED ON )
    set( PP_STANDALONE ON )
else()
    set( PP_STANDALONE OFF )
endif()

set( PP_NLOHMANN_INCLUDE "" CACHE PATH "Directory that contains nlohmann/json.hpp (standalone builds)" )

add_library( pinpointer_engine STATIC
    pp_text.cpp
    pp_normalize.cpp
    pp_anchors.cpp
    pp_roles.cpp
    pp_hints.cpp
    pp_stage1.cpp
    pp_booster.cpp
    pp_rules.cpp
    pp_model.cpp
    pp_engine.cpp
)

target_include_directories( pinpointer_engine PUBLIC ${CMAKE_CURRENT_SOURCE_DIR} )

if( PP_NLOHMANN_INCLUDE )
    target_include_directories( pinpointer_engine PUBLIC ${PP_NLOHMANN_INCLUDE} )
elseif( NOT PP_STANDALONE )
    target_include_directories( pinpointer_engine PUBLIC ${CMAKE_SOURCE_DIR}/thirdparty/nlohmann_json )
endif()

# The engine is linked into a shared module, so it must be position independent.
set_target_properties( pinpointer_engine PROPERTIES POSITION_INDEPENDENT_CODE ON )

if( PP_STANDALONE )
    if( NOT MSVC )
        target_compile_options( pinpointer_engine PRIVATE -Wall -Wextra )
    endif()

    add_executable( pp_test_parity tests/test_parity.cpp )
    target_link_libraries( pp_test_parity PRIVATE pinpointer_engine )

    add_executable( pp_corpus_sweep tests/corpus_sweep.cpp )
    target_link_libraries( pp_corpus_sweep PRIVATE pinpointer_engine )

    add_executable( pp_test_essentials tests/test_essentials.cpp )
    target_link_libraries( pp_test_essentials PRIVATE pinpointer_engine )

    add_executable( pp_fuzz_queries tests/fuzz_queries.cpp )
    target_link_libraries( pp_fuzz_queries PRIVATE pinpointer_engine )

    enable_testing()
    set( PP_MODEL_FILE "" CACHE FILEPATH "Model bundle for the parity test" )
    set( PP_GOLDEN_DIR "${CMAKE_CURRENT_SOURCE_DIR}/tests/golden" CACHE PATH "Golden vector directory" )

    if( PP_MODEL_FILE )
        add_test( NAME pp_parity COMMAND pp_test_parity ${PP_MODEL_FILE} ${PP_GOLDEN_DIR} )
    endif()

    # The cross-pin context model: 200 complete payloads of the Python reference, replayed through the engine.
    set( PP_CONTEXT_MODEL_FILE "" CACHE FILEPATH "Context model bundle (models/v3/pinpointer-model-v3.json)" )

    if( PP_CONTEXT_MODEL_FILE )
        add_test( NAME pp_context_parity
                  COMMAND pp_corpus_sweep ${PP_CONTEXT_MODEL_FILE} ${CMAKE_CURRENT_SOURCE_DIR}/tests/golden_v3/cases.ndjson )
        add_test( NAME pp_essentials COMMAND pp_test_essentials ${PP_CONTEXT_MODEL_FILE} )
    endif()
endif()
