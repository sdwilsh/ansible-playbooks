# Unlock the vault

The vault password is in Proton Pass.  On the host, log in with `pass-cli login`.
The devcontainer runs `scripts/unlock-vault.sh` on the host when it starts.  If
that fails, run the script again on the host.

# Provision a new host

## Prerequisites

## Do the Provision

1) Add the hostname to `prod-inventory`, and to its `[provision]` group
2) Connect to the machine with the provision account (adds this to known hosts):

```
ssh provision@{{ hostname }} echo 'success!'
```

```
ansible-playbook \
    -l {{ hostname }} \
    plays/provision.yml \
    -u provision \
    --ask-pass \
    --ask-become-pass \
    --ssh-common-args="-o PasswordAuthentication=yes"
```

3) Remove the hostname from the `[provision]` group.

Note: The user `provision` will be removed automatically when the `common` role is run not as that user.
