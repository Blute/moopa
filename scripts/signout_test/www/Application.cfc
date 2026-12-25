component {
    this.name = "moopa_signout_probe";
    this.sessionManagement = true;
    this.localMode = "modern";

    function onApplicationStart() {
        application.lib = { signin: new moopa.lib.signin(), signin_device: new moopa.scripts.signout_test.signin_device() };
    }
}
