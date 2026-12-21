project(nord-locales)
set(TARGET ${PROJECT_NAME})

set(SOURCES
    localesservice.cpp
    localesservice.h
    main.cpp
)

add_executable(${TARGET} ${SOURCES})
target_link_libraries(${TARGET}
    Nord::ToolkitBase
    cutefish-core-common
)

configure_file(org.cutefish.Locales.service.in org.cutefish.Locales.service @ONLY)
configure_file(${TARGET}.service.in ${TARGET}.service @ONLY)

install(TARGETS ${TARGET} DESTINATION ${CMAKE_INSTALL_LIBEXECDIR})
install(FILES org.cutefish.Locales.conf DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/dbus-1/system.d)
install(FILES ${CMAKE_CURRENT_BINARY_DIR}/org.cutefish.Locales.service
        DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/dbus-1/system-services)
install(FILES ${CMAKE_CURRENT_BINARY_DIR}/${TARGET}.service DESTINATION lib/systemd/system)
install(FILES org.cutefish.locales.policy DESTINATION ${CMAKE_INSTALL_DATAROOTDIR}/polkit-1/actions)
