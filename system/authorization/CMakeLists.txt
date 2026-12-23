cmake_minimum_required(VERSION 3.16)

project(NordAuthorization LANGUAGES C)

set(CMAKE_C_STANDARD 11)
set(CMAKE_C_STANDARD_REQUIRED ON)

find_library(PAM_LIBRARY NAMES pam REQUIRED)
find_library(PAM_MISC_LIBRARY NAMES pam_misc REQUIRED)

add_library(nord-admin-auth STATIC
    admin_auth.c
)

target_include_directories(nord-admin-auth PUBLIC
    ${CMAKE_CURRENT_SOURCE_DIR}
)

target_link_libraries(nord-admin-auth PUBLIC
    ${PAM_LIBRARY}
)

target_compile_options(nord-admin-auth PRIVATE
    -Wall
    -Wextra
    -Wpedantic
)

add_executable(nord-admin-authenticate
    authenticate.c
)

target_link_libraries(nord-admin-authenticate PRIVATE
    nord-admin-auth
    ${PAM_MISC_LIBRARY}
)

install(TARGETS nord-admin-authenticate
    RUNTIME DESTINATION bin
)


add_executable(nord-admin-authenticate-fd
    authenticate_fd.c
)

target_link_libraries(nord-admin-authenticate-fd PRIVATE
    nord-admin-auth
)

target_compile_options(nord-admin-authenticate-fd PRIVATE
    -Wall
    -Wextra
    -Wpedantic
)

install(TARGETS nord-admin-authenticate-fd
    RUNTIME DESTINATION bin
    PERMISSIONS OWNER_READ OWNER_WRITE OWNER_EXECUTE
)

# Desktop session authentication is independent of administrator approval.
add_executable(nord-session-authenticate-fd
    session_auth.c
    session_authenticate_fd.c
)

target_link_libraries(nord-session-authenticate-fd PRIVATE
    ${PAM_LIBRARY}
)

target_compile_options(nord-session-authenticate-fd PRIVATE
    -Wall -Wextra -Wpedantic
)

install(TARGETS nord-session-authenticate-fd
    RUNTIME DESTINATION bin
    PERMISSIONS OWNER_READ OWNER_WRITE OWNER_EXECUTE
)
