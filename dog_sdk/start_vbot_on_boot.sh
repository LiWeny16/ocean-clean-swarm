#!/bin/sh
# logind starts the user's default target, including the enabled arena service.

attempt=0
while [ "$attempt" -lt 20 ]; do
    if timeout 5s loginctl --no-ask-password enable-linger; then
        exit 0
    fi
    attempt=$((attempt + 1))
    sleep 3
done

logger -t ocean-vbot-boot 'Failed to enable user lingering after 20 attempts'
exit 1
