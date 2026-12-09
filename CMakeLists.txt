cmake_minimum_required(VERSION 3.22)

project(NordShell VERSION 0.1.0 LANGUAGES CXX)

set(CMAKE_CXX_STANDARD 20)
set(CMAKE_CXX_STANDARD_REQUIRED ON)
set(CMAKE_CXX_EXTENSIONS OFF)

find_package(NordToolkit REQUIRED)

add_executable(nord-shell
    src/core/main.cpp
    src/components/dock.cpp
)

target_include_directories(nord-shell PRIVATE src)
target_link_libraries(nord-shell PRIVATE Nord::Toolkit)

install(TARGETS nord-shell
    RUNTIME DESTINATION bin
)
