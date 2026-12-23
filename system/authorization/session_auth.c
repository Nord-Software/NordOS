#define _DEFAULT_SOURCE

#include "session_auth.h"

#include <grp.h>
#include <pwd.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>

#define NORD_PAM_SERVICE "nord-session-authentication"

static int authorized_account(
    const char *username,
    uid_t *identity
)
{
    if (!username || !*username || strlen(username) > 128)
        return 0;

    struct passwd *account = getpwnam(username);

    if (!account || account->pw_uid == 0)
        return 0;

    *identity = account->pw_uid;
    return 1;
}

int nord_session_authenticate(
    const char *username,
    const struct pam_conv *conversation
)
{
    if (geteuid() != 0 ||
        !conversation ||
        !conversation->conv)
        return 0;

    uid_t original_uid;

    if (!authorized_account(username, &original_uid))
        return 0;

    pam_handle_t *handle = NULL;

    int status = pam_start(
        NORD_PAM_SERVICE,
        username,
        conversation,
        &handle
    );

    if (status != PAM_SUCCESS)
        return 0;

    status = pam_authenticate(
        handle,
        PAM_DISALLOW_NULL_AUTHTOK
    );

    if (status == PAM_SUCCESS) {
        status = pam_acct_mgmt(
            handle,
            PAM_DISALLOW_NULL_AUTHTOK
        );
    }

    const void *authenticated = NULL;

    if (status == PAM_SUCCESS) {
        status = pam_get_item(
            handle,
            PAM_USER,
            &authenticated
        );
    }

    uid_t final_uid;

    int approved =
        status == PAM_SUCCESS &&
        authenticated != NULL &&
        strcmp(authenticated, username) == 0 &&
        authorized_account(username, &final_uid) &&
        final_uid == original_uid;

    int cleanup = pam_end(handle, status);

    return approved && cleanup == PAM_SUCCESS;
}
