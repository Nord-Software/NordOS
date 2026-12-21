project(nord-privacy)
set(TARGET ${PROJECT_NAME})

set(SOURCES
    captureswitches.cpp
    captureswitches.h
    main.cpp
    privacyservice.cpp
    privacyservice.h
    usbcameras.cpp
    usbcameras.h
)

add_executable(${TARGET} ${SOURCES})
target_link_libraries(${TARGET}
    Nord::ToolkitBase
    cutefish-core-common
)

configure_file(org.cutefish.Privacy.service.in org.cutefish.Privacy.service @ONLY)
configure_file(${TARGET}.service.in ${TARGET}.service @ONLY)

install(TARGETS ${TARGET} DESTINATION ${CMAKE_INSTALL_LIBEXECDIR})
install(FILES org.cutefish.Privacy.conf DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/dbus-1/system.d)
install(FILES ${CMAKE_CURRENT_BINARY_DIR}/org.cutefish.Privacy.service
        DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/dbus-1/system-services)
install(FILES ${CMAKE_CURRENT_BINARY_DIR}/${TARGET}.service DESTINATION lib/systemd/system)
install(FILES org.cutefish.privacy.policy DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/polkit-1/actions)
install(FILES 60-cutefish-privacy.rules DESTINATION lib/udev/rules.d)
