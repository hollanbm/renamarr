#!/usr/bin/env bash
set -euo pipefail

channel=$1
config=".zensical-$channel.toml"
trap 'rm -f "$config"' EXIT

if [[ $channel == preview ]]; then
  sed -e '/^site_url/s|/"$|/preview/"|' -e 's|site/release|site/preview|' zensical.toml > "$config"
else
  cp zensical.toml "$config"
fi

# Both sites have their own navigation. Only link directly to pages in the other build.
{
  echo '[project.extra]'
  printf 'channel = "%s"\n' "$channel"
  printf 'revision = "%s"\n' "${DOCS_VERSION:-$(git rev-parse --short HEAD)}"
  echo 'other_pages = ['
  (
    cd "${OTHER_DOCS:-docs}"
    find . -name '*.md' ! -path './index.md' | while read -r file; do
      path=${file#./}
      path=${path%/index.md}
      printf '  "%s/",\n' "${path%.md}"
    done
  )
  echo ']'
} >> "$config"

uv run --locked --isolated --only-group docs zensical build --clean --strict --config-file "$config"
