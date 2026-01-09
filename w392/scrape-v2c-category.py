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
import traceback
import sqlite3

import pywikibot

site = pywikibot.Site("commons", "commons")
category = pywikibot.Category(site, "Category:Uploaded_with_video2commons")


def init_db():
    conn = sqlite3.connect("videos.db")
    cursor = conn.cursor()

    cursor.execute(
        """
        CREATE TABLE IF NOT EXISTS videos (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            title TEXT NOT NULL UNIQUE,
            status TEXT NOT NULL,
            data TEXT NOT NULL,
            info TEXT
        )
        """
    )
    conn.commit()

    return conn, cursor


def serialize(file_page):
    """Serialize a FilePage with its history to a JSON-compatible dict."""

    # Get file history and sort by timestamp (oldest first).
    history = list(file_page.get_file_history().values())
    history.sort(key=lambda info: info.timestamp)

    # NOTE: This is additional data we can get, but don't need for now.
    # "labels": file_page.data_item().labels.toJSON(),
    # "claims": file_page.data_item().statements.toJSON(),

    return {
        "title": file_page.title(),
        "url": file_page.full_url(),
        "current_file": {
            "url": file_page.get_file_url(),
            "size": getattr(file_page.latest_file_info, "size", None),
            "width": getattr(file_page.latest_file_info, "width", None),
            "height": getattr(file_page.latest_file_info, "height", None),
            "mime": getattr(file_page.latest_file_info, "mime", None),
            "sha1": getattr(file_page.latest_file_info, "sha1", None),
            "timestamp": file_page.latest_file_info.timestamp.isoformat(),
            "user": getattr(file_page.latest_file_info, "user", None),
            "comment": getattr(file_page.latest_file_info, "comment", None),
        },
        "history": [
            {
                "timestamp": info.timestamp.isoformat(),
                "user": getattr(info, "user", None),
                "comment": getattr(info, "comment", None),
                "size": getattr(info, "size", None),
                "width": getattr(info, "width", None),
                "height": getattr(info, "height", None),
                "url": getattr(info, "url", None),
                "sha1": getattr(info, "sha1", None),
            }
            for info in history
        ],
    }


def main():
    conn, cursor = init_db()
    total_inserted = 0

    try:
        pages = category.articles(
            namespaces=6,
            sortby="timestamp",
            reverse=False,
            recurse=False,
        )

        for page in pages:
            try:
                cursor.execute(
                    "INSERT INTO videos (title, status, data) VALUES (?, ?, ?)",
                    (
                        page.title(),
                        "unprocessed",
                        json.dumps(serialize(page), ensure_ascii=False),
                    ),
                )
                conn.commit()
                total_inserted += 1

                logging.info(f"Saved metadata for {page.title()}")
            except Exception as e:
                conn.rollback()

                logging.error(
                    f"Failed to save metadata for {page.title()}: {e}\n\n"
                    f"{traceback.format_exc()}"
                )

        logging.info(
            f"Successfully saved metadata for {total_inserted} videos to videos.db"
        )
    finally:
        cursor.close()
        conn.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.DEBUG)
    main()
