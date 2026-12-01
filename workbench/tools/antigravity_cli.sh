#!/usr/bin/env bash
# systemd has no SSH-shell proxy exports. Resolve the Windows gateway per launch.
set -euo pipefail
if [[ -z "${HTTPS_PROXY:-${https_proxy:-}}" ]]; then
    agy_windows_gateway=$(ip -4 route show default | awk 'NR == 1 {print $3}')
    if [[ -z "$agy_windows_gateway" ]]; then
        echo 'Antigravity: WSL Windows gateway is unavailable' >&2
        exit 1
    fi
    agy_proxy="http://${agy_windows_gateway}:7897"
    export http_proxy="${http_proxy:-$agy_proxy}"
    export HTTP_PROXY="${HTTP_PROXY:-$http_proxy}"
    export https_proxy="$agy_proxy"
    export HTTPS_PROXY="$https_proxy"
fi
export no_proxy="${no_proxy:-localhost,127.0.0.1,::1,feishu.cn,.feishu.cn,feishu.net,.feishu.net,larksuite.com,.larksuite.com}"
export NO_PROXY="${NO_PROXY:-$no_proxy}"
exec "${ANTIGRAVITY_CLI:-$HOME/.local/bin/agy}" "$@"
