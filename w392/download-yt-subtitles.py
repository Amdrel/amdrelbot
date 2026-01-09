#!/usr/bin/env python3

# Copyright (C) 2025 Jamie Kuppens
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

import json
import logging
import os
import re
import sqlite3
import sys
import time
import traceback

import yt_dlp

BATCH_SIZE = 1000
SUBTITLES_DIR = "./subtitles"
MAX_VIDEOS_PER_RUN = 100

YOUTUBE_REGEX = (
    r"(https?://)?(www\.)?"
    r"(youtube|youtu|youtube-nocookie)\.(com|be)/"
    r"(watch\?.*?(?=v=)v=|embed/|v/|.+\?v=)?([^&=%\?]{11})"
)
YOUTUBE_ID_REGEX = r"^[a-zA-Z0-9_-]{11}$"

TERMINATED_ERROR = "Video unavailable. This video is no longer available because the YouTube account associated with this video has been terminated."
AGE_ERROR = (
    "Sign in to confirm your age. This video may be inappropriate for some users."
)
MEMBERSHIP_ERROR = "This video is available to this channel's members"
MEMBERSHIP_ERROR2 = "Join this channel to get access to members-only content"
RATELIMIT_ERROR = (
    "The current session has been rate-limited by YouTube for up to an hour."
)
VIDEO_REMOVED_ERROR = "Video unavailable. This video has been removed by the uploader"
VIDEO_UNAVAILABLE_ERROR = "Video unavailable"
VIDEO_PRIVATE_ERROR = "Private video"
TOS_ERROR = "This video has been removed"
VPN_ERROR = "VPN/Proxy Detected"
COUNTRY_ERROR = "The uploader has not made this video available in your country"


def get_videos(conn: sqlite3.Connection):
    """Fetch metadata for all unprocessed videos from the database."""

    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            SELECT id, data FROM videos
            WHERE status = 'unprocessed'
            ORDER BY id ASC
            """
        )

        while True:
            rows = cursor.fetchmany(BATCH_SIZE)
            if not rows:
                break

            yield from rows
    finally:
        cursor.close()


def get_youtube_videos(conn: sqlite3.Connection):
    """Fetch metadata for all YouTube videos from the database."""

    for result in get_videos(conn):
        id = int(result[0])
        metadata = json.loads(result[1])
        youtube_id = None

        # Scan through comments of each revision of the file to determine
        # the YouTube ID of the source video.
        for record in metadata["history"]:
            match = re.search(YOUTUBE_REGEX, record["comment"])
            if match:
                youtube_id = str(match.group(6))
                break

        if youtube_id and re.match(YOUTUBE_ID_REGEX, youtube_id):
            yield id, metadata, youtube_id


def process_video(
    conn: sqlite3.Connection, dl: yt_dlp.YoutubeDL, id: int, youtube_id: str
):
    """Download subtitles for a YouTube video and saves extracted info."""

    url = f"https://www.youtube.com/watch?v={youtube_id}"
    info = dl.extract_info(url, download=True, ie_key="Youtube")

    cursor = conn.cursor()
    try:
        cursor.execute(
            "UPDATE videos SET status = 'downloaded', info = ? WHERE id = ?",
            (json.dumps(info, ensure_ascii=False), id),
        )
        conn.commit()
    finally:
        cursor.close()

    return info


def set_video_status(conn: sqlite3.Connection, id: int, status: str):
    """Set a custom video status."""

    cursor = conn.cursor()
    try:
        cursor.execute("UPDATE videos SET status = ? WHERE id = ?", (status, id))
        conn.commit()
    finally:
        cursor.close()


def main():
    os.makedirs(SUBTITLES_DIR, exist_ok=True)

    params = {
        "cachedir": "/tmp/",
        "format": "bestvideo+bestaudio/best",
        "fragment_retries": 10,
        "no_warnings": True,
        "noplaylist": True,
        "outtmpl": f"{SUBTITLES_DIR}/%(id)s.%(ext)s",
        "skip_download": True,
        "subtitlesformat": "srt/ass/vtt/best",
        "subtitleslangs": ["all", "-live_chat"],
        "writeautomaticsub": False,
        "writedescription": False,
        "writeinfojson": False,
        "writesubtitles": True,
        "postprocessors": [
            {
                "key": "FFmpegSubtitlesConvertor",
                "format": "srt",
            }
        ],
        "max_sleep_interval": 10,
        "prefer_ffmpeg": True,
        "prefer_free_formats": True,
        "quiet": True,
        "retries": 10,
        "sleep_interval": 10,
        "sleep_interval_requests": 3,
        "sleep_interval_subtitles": 6,
    }

    conn = sqlite3.connect("videos.db")
    total_processed = 0

    logging.info(f"Starting processing of unprocessed videos")

    try:
        with yt_dlp.YoutubeDL(params) as dl:
            for id, metadata, youtube_id in get_youtube_videos(conn):
                total_processed += 1
                title = metadata["title"]

                logging.info(
                    f"Prosessing for video with title {title} "
                    f"(id: {youtube_id}, total: {total_processed})"
                )

                try:
                    info = process_video(conn, dl, id, youtube_id)
                    has_subtitles = info and bool(info.get("subtitles"))

                    logging.info(
                        f"Successfully processed {title} "
                        f"(id: {youtube_id}, subtitles: {has_subtitles}, total: {total_processed})"
                    )
                except yt_dlp.utils.DownloadError as e:
                    if str(e).find(TERMINATED_ERROR) != -1:
                        set_video_status(conn, id, "terminated")
                    elif str(e).find(AGE_ERROR) != -1:
                        set_video_status(conn, id, "age_restricted")
                    elif str(e).find(MEMBERSHIP_ERROR) != -1:
                        set_video_status(conn, id, "membership")
                    elif str(e).find(MEMBERSHIP_ERROR2) != -1:
                        set_video_status(conn, id, "membership")
                    elif str(e).find(VIDEO_REMOVED_ERROR) != -1:
                        set_video_status(conn, id, "removed")
                    elif str(e).find(VIDEO_PRIVATE_ERROR) != -1:
                        set_video_status(conn, id, "private")
                    elif str(e).find(VIDEO_UNAVAILABLE_ERROR) != -1:
                        set_video_status(conn, id, "unavailable")
                    elif str(e).find(TOS_ERROR) != -1:
                        set_video_status(conn, id, "tos")
                    elif str(e).find(VPN_ERROR) != -1:
                        set_video_status(conn, id, "vpn")
                    elif str(e).find(COUNTRY_ERROR) != -1:
                        set_video_status(conn, id, "country")
                    else:
                        set_video_status(conn, id, "failed")

                    logging.error(
                        f"Failed to process {title} "
                        f"(id: {youtube_id}, total: {total_processed})"
                        f"\n\n{traceback.format_exc()}"
                    )

                    if str(e).find(RATELIMIT_ERROR) != -1:
                        logging.info("Sleeping for an hour due to rate limit")
                        time.sleep(60 * 60)  # Sleep for an hour
                except Exception:
                    logging.error(
                        f"Failed to process {title} "
                        f"(id: {youtube_id}, total: {total_processed})"
                        f"\n\n{traceback.format_exc()}"
                    )

                # Check if we've hit the limit to restart and avoid memory leak
                if total_processed >= MAX_VIDEOS_PER_RUN:
                    logging.info(
                        f"Reached {MAX_VIDEOS_PER_RUN} videos processed. "
                        "Exiting with code 5 to restart and clear memory."
                    )
                    time.sleep(10)  # Sleep to avoid rate limit
                    sys.exit(5)
    finally:
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)

    main()
