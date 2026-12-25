cmake_minimum_required(VERSION 3.22)

project(NordShell VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(NordToolkit REQUIRED)

add_library(nord-shell-applications STATIC
    src/core/application_catalog.cpp
    src/core/dock_pins.cpp
)
target_include_directories(nord-shell-applications PUBLIC src)
target_link_libraries(nord-shell-applications PUBLIC Nord::ToolkitBase)

add_executable(nord-shell
    src/core/main.cpp
    src/components/dock.cpp
    src/components/system_settings_pill.cpp
)

target_link_libraries(nord-shell PRIVATE Nord::Toolkit nord-shell-applications)

install(TARGETS nord-shell
    RUNTIME DESTINATION bin
)

option(BUILD_TESTING "Build Nord Shell tests" OFF)
if(BUILD_TESTING)
    enable_testing()

    add_executable(system-client-test tests/system_client_test.cpp)
    target_link_libraries(system-client-test PRIVATE nord-shell-applications)
    add_test(NAME system-client COMMAND system-client-test)
    set_tests_properties(system-client PROPERTIES TIMEOUT 20)

    add_executable(system-transport-test tests/system_transport_test.cpp)
    target_link_libraries(system-transport-test PRIVATE nord-shell-applications)
    add_test(NAME system-transport COMMAND system-transport-test)

    add_executable(system-protocol-test tests/system_protocol_test.cpp)
    target_link_libraries(system-protocol-test PRIVATE nord-shell-applications)
    add_test(NAME system-protocol COMMAND system-protocol-test)

    add_executable(dock-pins-test tests/dock_pins_test.cpp)
    target_link_libraries(dock-pins-test PRIVATE nord-shell-applications)
    add_test(NAME dock-pins COMMAND dock-pins-test)

    add_executable(dock-group-test tests/dock_group_test.cpp)
    target_link_libraries(dock-group-test PRIVATE Nord::Toolkit nord-shell-applications)
    add_test(NAME dock-group COMMAND dock-group-test)
    add_executable(application-catalog-test tests/application_catalog_test.cpp)
    target_link_libraries(application-catalog-test PRIVATE nord-shell-applications)
    add_test(NAME application-catalog COMMAND application-catalog-test)
    set_tests_properties(application-catalog PROPERTIES TIMEOUT 20)
endif()
