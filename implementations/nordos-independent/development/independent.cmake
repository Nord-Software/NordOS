# Keep Buildroot's compiler, sysroot and flags. Resolve NordToolkit from
# the same install used to assemble the desktop, even with an old cache.
include("$ENV{NORD_SDK_ROOT}/share/buildroot/toolchainfile.cmake")
set(NordToolkit_DIR "$ENV{NORD_TOOLKIT_PREFIX}/lib/cmake/NordToolkit"
    CACHE PATH "NordOS independent Toolkit" FORCE)
if(NOT EXISTS "${NordToolkit_DIR}/NordToolkitConfig.cmake")
    # Bootstrap can build the Toolkit itself. Consumers must never fall
    # back to an older copy left in the Buildroot sysroot.
    set(CMAKE_DISABLE_FIND_PACKAGE_NordToolkit TRUE)
    message(STATUS "NordToolkit is not staged yet. Run forge/forge sdk first.")
endif()
