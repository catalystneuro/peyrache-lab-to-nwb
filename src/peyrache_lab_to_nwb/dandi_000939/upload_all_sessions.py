"""Upload the annotated DANDI:000939 sessions to the draft version of a Dandiset.

Each session is downloaded, annotated, uploaded and then deleted locally before the next one starts, so
the disk only ever holds one session (the published file and its annotated export, up to about 60 GB).

The upload replaces the asset at the same path in the draft version. It does not publish a new version.
"""

from __future__ import annotations

import os
from pathlib import Path

from dandi.consts import known_instances
from dandi.dandiapi import DandiAPIClient
from dandi.download import download
from dandi.exceptions import NotFoundError
from dandi.upload import UploadExisting, upload

from .convert_all_sessions import get_asset_paths
from .convert_session import load_metadata, session_to_nwb

API_KEY_NAMES = {"dandi": "DANDI_API_KEY", "dandi-sandbox": "DANDI_SANDBOX_API_KEY"}


def is_uploaded(asset_path: str, dandiset_id: str, dandi_instance: str) -> bool:
    """Return whether the annotated file of a session is in the draft version of the target Dandiset.

    It is when the target has an asset at that path whose checksum differs from the published file's.
    A target asset with the published checksum is the published file itself.
    """
    published_metadata = load_metadata()["Dandiset"]
    with DandiAPIClient() as published_client, DandiAPIClient.for_dandi_instance(dandi_instance) as target_client:
        published = published_client.get_dandiset(published_metadata["identifier"], published_metadata["version"])
        target = target_client.get_dandiset(dandiset_id, "draft")
        published_checksum = published.get_asset_by_path(asset_path).get_raw_digest()
        try:
            target_checksum = target.get_asset_by_path(asset_path).get_raw_digest()
        except NotFoundError:
            return False
    return target_checksum != published_checksum


def dataset_to_dandi(
    dandiset_id: str,
    dandi_instance: str,
    staging_dir_path: str | Path,
    download_dir_path: str | Path,
    delete_local_files: bool = True,
    verbose: bool = True,
) -> None:
    """Annotate every session that is not yet uploaded and upload it to the draft of ``dandiset_id``.

    Stops at the first session that fails. Run it again to continue: sessions already uploaded are skipped.

    Parameters
    ----------
    dandiset_id
        The Dandiset to upload to, e.g. ``"000939"``. On the sandbox this is the ID of a Dandiset created
        there for testing.
    dandi_instance
        ``"dandi"`` for the production archive or ``"dandi-sandbox"`` for the sandbox. The API key is read
        from ``DANDI_API_KEY`` or ``DANDI_SANDBOX_API_KEY``.
    staging_dir_path
        The annotated files are written to ``{staging_dir_path}/{dandiset_id}/{asset_path}`` and uploaded
        from there.
    download_dir_path
        The published files are downloaded to ``{download_dir_path}/{asset_path}``.
    delete_local_files
        Delete the published file and the annotated file of a session once its upload is verified.
    """
    api_key_name = API_KEY_NAMES[dandi_instance]
    if api_key_name not in os.environ:
        raise EnvironmentError(f"Set {api_key_name} to upload to '{dandi_instance}'.")

    staging_dir_path = Path(staging_dir_path)
    download_dir_path = Path(download_dir_path)
    dandiset_dir_path = staging_dir_path / dandiset_id
    if not (dandiset_dir_path / "dandiset.yaml").is_file():
        staging_dir_path.mkdir(parents=True, exist_ok=True)
        dandiset_url = f"{known_instances[dandi_instance].gui}/dandiset/{dandiset_id}/draft"
        download(dandiset_url, staging_dir_path, get_metadata=True, get_assets=False)

    asset_paths = [
        asset_path
        for asset_path in get_asset_paths()
        if not is_uploaded(asset_path, dandiset_id=dandiset_id, dandi_instance=dandi_instance)
    ]
    for index, asset_path in enumerate(asset_paths, start=1):
        if verbose:
            print(f"[{index}/{len(asset_paths)}] {asset_path}")
        annotated_file_path = session_to_nwb(
            asset_path=asset_path,
            output_dir_path=dandiset_dir_path,
            download_dir_path=download_dir_path,
            overwrite=True,
            verbose=verbose,
        )
        upload(paths=[annotated_file_path], existing=UploadExisting.FORCE, dandi_instance=dandi_instance)

        if not is_uploaded(asset_path, dandiset_id=dandiset_id, dandi_instance=dandi_instance):
            raise RuntimeError(f"{asset_path} is not in the draft of {dandiset_id} after the upload.")
        if delete_local_files:
            annotated_file_path.unlink()
            (download_dir_path / asset_path).unlink()


if __name__ == "__main__":
    dataset_to_dandi(
        dandiset_id="000939",
        dandi_instance="dandi",
        staging_dir_path=Path("/Volumes/T9/nwb_output/dandi_000939"),
        download_dir_path=Path("/Volumes/T9/source_data/dandi/000939"),
    )
