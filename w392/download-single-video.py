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

import os
import yt_dlp

SUBTITLES_DIR = "./subtitles-test"
YOUTUBE_URL = "https://www.youtube.com/watch?v=74ijsBhbxSQ"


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
        "sleep_interval": 1,
        "sleep_interval_requests": 1,
        "sleep_interval_subtitles": 3,
    }

    print(f"Downloading subtitles for {YOUTUBE_URL}")

    with yt_dlp.YoutubeDL(params) as dl:
        info = dl.extract_info(YOUTUBE_URL, download=True, ie_key="Youtube")

        if info:
            has_subtitles = bool(info.get("subtitles"))
            print(f"Video title: {info.get('title')}")
            print(f"Has subtitles: {has_subtitles}")

            if has_subtitles:
                print(f"Available subtitle languages: {list(info['subtitles'].keys())}")
        else:
            print("Failed to extract video information")


if __name__ == "__main__":
    main()
