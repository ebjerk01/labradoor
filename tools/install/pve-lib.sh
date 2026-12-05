# Sourced by the pve-*.sh scripts (Proxmox host, root). Defines functions only.
DEBIAN_BASE=https://cloud.debian.org/images/cloud/trixie/latest
DEBIAN_IMG=debian-13-genericcloud-amd64.qcow2

need_pve_root() {
  [ "$(id -u)" = 0 ] || { echo "run as root on the Proxmox VE host" >&2; exit 1; }
  command -v pveum >/dev/null && [ -d /etc/pve ] || { echo "this is not a Proxmox VE host (run it on the host, not in a VM)" >&2; exit 1; }
}

# fetch_debian_image -> prints the local path. The checksum is checked on every call, cached image included;
# a mismatch means re-download.
fetch_debian_image() {
  local img="/var/tmp/$DEBIAN_IMG" sum
  sum="$(curl -fsSL --proto '=https' "$DEBIAN_BASE/SHA512SUMS" | awk -v f="$DEBIAN_IMG" '$2==f {print $1}')"
  [ -n "$sum" ] || { echo "$DEBIAN_IMG not listed in SHA512SUMS (network?)" >&2; return 1; }
  if ! { [ -s "$img" ] && echo "$sum  $img" | sha512sum -c --quiet - >/dev/null 2>&1; }; then
    echo "downloading $DEBIAN_IMG" >&2
    curl -fsSL --proto '=https' -o "$img.part" "$DEBIAN_BASE/$DEBIAN_IMG"
    echo "$sum  $img.part" | sha512sum -c --quiet - >&2 || { rm -f "$img.part"; echo "checksum mismatch" >&2; return 1; }
    mv "$img.part" "$img"
  fi
  echo "$img"
}

# ensure_vendor_snippet STORAGE -> prints the volume id of cloud-init vendor data that installs qemu-guest-agent on
# first boot (so the VM's IP is known through the Proxmox API). Enables 'snippets' on that storage if needed.
ensure_vendor_snippet() {
  local s="$1" content dir
  content="$(pvesh get "/storage/$s" --output-format json | perl -MJSON::PP -0777 -ne 'print decode_json($_)->{content} // ""')"
  case ",$content," in *,snippets,*) ;; *)
    echo "enabling snippets on storage $s" >&2; pvesm set "$s" --content "${content:+$content,}snippets" >&2;; esac
  dir="$(dirname "$(pvesm path "$s:snippets/agent-vendor.yaml")")"; mkdir -p "$dir"
  cat > "$dir/agent-vendor.yaml.tmp" <<'YAML'
#cloud-config
packages: [qemu-guest-agent]
runcmd:
  - [systemctl, enable, --now, qemu-guest-agent]
YAML
  mv "$dir/agent-vendor.yaml.tmp" "$dir/agent-vendor.yaml"
  echo "$s:snippets/agent-vendor.yaml"
}

# vmid_in_use ID: any guest config with that id on any node of the cluster
vmid_in_use() {
  local f
  for f in /etc/pve/nodes/*/qemu-server/"$1".conf /etc/pve/nodes/*/lxc/"$1".conf; do [ -e "$f" ] && return 0; done
  return 1
}
