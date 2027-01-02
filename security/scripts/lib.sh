# shellcheck shell=bash
# copy_sources <folder> [path]: copy the files git knows about, never ignored
# ones (.env, node_modules). Run it from the repository root.
copy_sources() {
  local dest="$1" path="${2:-.}"
  git ls-files -z --cached --others --exclude-standard -- "$path" |
    while IFS= read -r -d '' f; do
      # A deleted or linked file is skipped: a link could point outside the repo.
      if [[ -f "$f" && ! -L "$f" ]]; then printf '%s\0' "$f"; fi
    done | tar --null -T - -cf - | tar -xf - -C "$dest"
}
