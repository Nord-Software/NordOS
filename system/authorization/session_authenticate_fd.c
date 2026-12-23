#define _DEFAULT_SOURCE

#include "session_auth.h"

#include <errno.h>
#include <fcntl.h>
#include <limits.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/prctl.h>
#include <sys/resource.h>
#include <sys/socket.h>
#include <unistd.h>

#define MAX_CREDENTIAL_BYTES 1024
#define AUTHENTICATION_TIMEOUT 120

struct credential {
    char value[MAX_CREDENTIAL_BYTES + 1];
    int supplied;
};

static int read_exact(
    int descriptor,
    void *buffer,
    size_t length
)
{
    unsigned char *output = buffer;

    while (length > 0) {
        ssize_t count = read(
            descriptor, output, length
        );

        if (count < 0 && errno == EINTR)
            continue;

        if (count <= 0)
            return 0;

        output += count;
        length -= (size_t)count;
    }

    return 1;
}

static int private_socket(int descriptor)
{
    int domain = 0;
    int type = 0;

    socklen_t length = sizeof(domain);

    if (getsockopt(
            descriptor, SOL_SOCKET,
            SO_DOMAIN, &domain, &length
        ) != 0 || domain != AF_UNIX)
        return 0;

    length = sizeof(type);

    if (getsockopt(
            descriptor, SOL_SOCKET,
            SO_TYPE, &type, &length
        ) != 0 || type != SOCK_STREAM)
        return 0;

    struct sockaddr_storage peer;

    length = sizeof(peer);

    if (getpeername(
            descriptor,
            (struct sockaddr *)&peer,
            &length
        ) != 0)
        return 0;

    return fcntl(
        descriptor, F_SETFD, FD_CLOEXEC
    ) == 0;
}

static int credential_conversation(
    int count,
    const struct pam_message **messages,
    struct pam_response **responses,
    void *context
)
{
    struct credential *credential = context;

    if (count <= 0 || count > 32 ||
        !messages || !responses || !credential)
        return PAM_CONV_ERR;

    *responses = NULL;

    struct pam_response *output = calloc(
        (size_t)count, sizeof(*output)
    );

    if (!output)
        return PAM_BUF_ERR;

    for (int i = 0; i < count; ++i) {
        if (!messages[i])
            goto failure;

        switch (messages[i]->msg_style) {
        case PAM_PROMPT_ECHO_OFF:
            if (credential->supplied)
                goto failure;

            output[i].resp = strdup(
                credential->value
            );

            if (!output[i].resp)
                goto failure;

            credential->supplied = 1;

            explicit_bzero(
                credential->value,
                sizeof(credential->value)
            );

            break;

        case PAM_TEXT_INFO:
        case PAM_ERROR_MSG:
            break;

        default:
            goto failure;
        }
    }

    *responses = output;

    return PAM_SUCCESS;

failure:
    for (int i = 0; i < count; ++i) {
        if (output[i].resp) {
            explicit_bzero(
                output[i].resp,
                strlen(output[i].resp)
            );

            free(output[i].resp);
        }
    }

    free(output);

    return PAM_CONV_ERR;
}

int main(int argc, char **argv)
{
    if (geteuid() != 0 || argc != 3)
        return 1;

    /*
     * The descriptor and account identity must be
     * supplied by a trusted root-owned authority.
     *
     * Neither may originate from an application
     * requesting administrative privileges.
     */

    char *end = NULL;

    errno = 0;

    long descriptor_number = strtol(
        argv[2], &end, 10
    );

    if (errno || !end || *end ||
        descriptor_number < 3 ||
        descriptor_number > INT_MAX)
        return 1;

    int descriptor = (int)descriptor_number;

    struct rlimit core_limit = {0, 0};

    if (setrlimit(RLIMIT_CORE, &core_limit) != 0 ||
        prctl(PR_SET_DUMPABLE, 0) != 0)
        return 1;

    if (!private_socket(descriptor))
        return 1;

    alarm(AUTHENTICATION_TIMEOUT);

    struct credential credential = {0};

    unsigned char header[2];

    int approved = 0;

    if (!read_exact(descriptor, header, sizeof(header)))
        goto cleanup;

    size_t length =
        ((size_t)header[0] << 8) |
        (size_t)header[1];

    if (length == 0 ||
        length > MAX_CREDENTIAL_BYTES)
        goto cleanup;

    if (!read_exact(
            descriptor,
            credential.value,
            length
        ))
        goto cleanup;

    if (memchr(credential.value, '\0', length))
        goto cleanup;

    unsigned char trailing;

    ssize_t remaining;

    do {
        remaining = read(
            descriptor, &trailing, 1
        );
    } while (remaining < 0 && errno == EINTR);

    if (remaining != 0)
        goto cleanup;

    close(descriptor);
    descriptor = -1;

    const struct pam_conv conversation = {
        credential_conversation,
        &credential
    };

    approved = nord_session_authenticate(
        argv[1],
        &conversation
    );

    approved = approved && credential.supplied;

cleanup:
    explicit_bzero(
        &credential,
        sizeof(credential)
    );

    if (descriptor >= 0)
        close(descriptor);

    alarm(0);

    return approved ? 0 : 1;
}
