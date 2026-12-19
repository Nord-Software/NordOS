################################################################################
#
# nord-authorization
#
################################################################################

NORD_AUTHORIZATION_VERSION = 0.1.0
NORD_AUTHORIZATION_SITE = $(BR2_EXTERNAL_NORDOS_PATH)/../../../system/authorization
NORD_AUTHORIZATION_SITE_METHOD = local
NORD_AUTHORIZATION_DEPENDENCIES = linux-pam

NORD_AUTHORIZATION_CONF_OPTS = -DCMAKE_BUILD_TYPE=Release

define NORD_AUTHORIZATION_INSTALL_POLICY
	$(INSTALL) -D -m 0644 \
		$(@D)/pam/nord-admin-authentication \
		$(TARGET_DIR)/etc/pam.d/nord-admin-authentication
endef

NORD_AUTHORIZATION_POST_INSTALL_TARGET_HOOKS += NORD_AUTHORIZATION_INSTALL_POLICY

$(eval $(cmake-package))
