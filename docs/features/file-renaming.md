# File renaming

Renamarr uses the naming rules already configured in each service. It checks every series or movie for pending changes through the [Sonarr API](https://sonarr.tv/docs/api/) and [Radarr API](https://radarr.video/docs/api/) using [sonarr-py](https://github.com/devopsarr/sonarr-py) and [radarr-py](https://github.com/devopsarr/radarr-py).

## How requests are grouped

- **Sonarr** returns a [rename preview](https://sonarr.tv/docs/api/#/RenameEpisode/get_api_v3_rename) for each series. Renamarr groups the affected episode files into one rename command per series.
- **Radarr** returns a [rename preview](https://radarr.video/docs/api/#/RenameMovie/get_api_v3_rename) for each movie. Renamarr sends one batch command containing all affected movie IDs. Radarr processes all files associated with those movies.

## How success is measured

After a rename command completes, Renamarr requests another preview for each affected item. An item succeeds only when no files still need renaming. Remaining changes and verification errors count as failures for that item. Other items in the batch can still succeed.

Any file rename failure skips the [folder phase](folder-renaming.md) for this run. Renamarr retries pending file changes on subsequent runs. See [troubleshooting](../operations/troubleshooting.md) for repeated failures.
