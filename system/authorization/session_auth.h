#ifndef NORD_SESSION_AUTH_H
#define NORD_SESSION_AUTH_H

#include <security/pam_appl.h>

/*
 * Authenticate an explicitly authorized administrator.
 *
 * The calling system authority must run as root and establish
 * a trusted credential conversation independently.
 *
 * Returns 1 on success and 0 on denial or failure.
 */
int nord_session_authenticate(
    const char *username,
    const struct pam_conv *conversation
);

#endif
