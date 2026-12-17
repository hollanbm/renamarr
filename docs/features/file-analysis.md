# File analysis

If you transcode files after import, the codec information in Sonarr or Radarr can become stale. A filename that includes an audio or video codec may still describe the original file.

Set `analyze_files` to `true` to rescan your library before Renamarr checks for pending [file renames](file-renaming.md).

```yaml
renamarr:
  enabled: true
  analyze_files: true
```

Leave this option at its default of `false` if you don't need a rescan. Analysis uses the same [command polling settings](../configuration/command-polling.md) as renames.
