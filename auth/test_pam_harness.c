#define _POSIX_C_SOURCE 200809L

#include <security/pam_appl.h>
#include <security/pam_modules.h>
#include <stdio.h>
#include <string.h>

static const char *g_user = NULL;
static const char *g_service = NULL;

int pam_get_user(pam_handle_t *pamh, const char **user, const char *prompt)
{
    (void)pamh;
    (void)prompt;
    if (!g_user)
        return PAM_USER_UNKNOWN;
    *user = g_user;
    return PAM_SUCCESS;
}

int pam_get_item(const pam_handle_t *pamh, int item_type, const void **item)
{
    (void)pamh;
    if (item_type == PAM_SERVICE && g_service) {
        *item = g_service;
        return PAM_SUCCESS;
    }
    return PAM_BAD_ITEM;
}

void pam_syslog(const pam_handle_t *pamh, int priority, const char *fmt, ...)
{
    (void)pamh;
    (void)priority;
    (void)fmt;
}

int main(int argc, char **argv)
{
    if (argc < 4) {
        fprintf(stderr, "Usage: %s <conf_path> <user> <service>\n", argv[0]);
        return 99;
    }
    char conf_arg[512];
    snprintf(conf_arg, sizeof(conf_arg), "conf=%s", argv[1]);
    g_user = argv[2];
    g_service = argv[3];

    const char *pam_argv[1] = { conf_arg };
    int rc = pam_sm_authenticate(NULL, 0, 1, pam_argv);
    if (rc == PAM_SUCCESS) {
        puts("PAM_SUCCESS");
        return 0;
    }
    if (rc == PAM_IGNORE) {
        puts("PAM_IGNORE");
        return 10;
    }
    if (rc == PAM_AUTH_ERR) {
        puts("PAM_AUTH_ERR");
        return 20;
    }
    printf("PAM_OTHER_%d\n", rc);
    return 30;
}
