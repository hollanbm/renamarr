# Folder renaming

Enable `renamarr.rename_folders` to update series or movie folders that no longer match your naming format. This option defaults to `false`.

Renamarr checks the predicted folder name for each item. At the end of the run it groups moves by root folder and submits each group to the service's editor with the current `rootFolderPath`. This moves the folder in place.

| Service | Check                                                                                    | Move                                                                                      | Rescan after success |
| ------- | ---------------------------------------------------------------------------------------- | ----------------------------------------------------------------------------------------- | -------------------- |
| Sonarr  | [Series folder](https://sonarr.tv/docs/api/#/SeriesFolder/get_api_v3_series__id__folder) | [Series editor](https://sonarr.tv/docs/api/#v3/tag/serieseditor/PUT/api/v3/series/editor) | `RescanSeries`       |
| Radarr  | [Movie folder](https://radarr.video/docs/api/#/MovieFolder/get_api_v3_movie__id__folder) | [Movie editor](https://radarr.video/docs/api/#/MovieEditor/put_api_v3_movie_editor)       | `RefreshMovie`       |

## Partial results

A file rename failure skips the entire folder phase. Otherwise Renamarr compares the command lists before and after each editor request. It matches the destination root, item IDs and source paths. If the service deduplicates a request, Renamarr can reuse an exact queued or running match.

A missing or ambiguous match fails that batch. Submission, [polling](../configuration/command-polling.md) or completion failures also prevent that batch's rescan. Other root folders can still proceed. Renamarr waits for a successful move before submitting the rescan at default priority.
