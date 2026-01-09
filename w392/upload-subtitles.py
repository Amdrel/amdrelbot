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
import os
import re
import sqlite3
import sys

from argparse import ArgumentParser
from datetime import datetime
from typing import Iterator

import pywikibot

from anthropic import Anthropic
from anthropic.types import TextBlock
from pywikibot.site import BaseSite

# Commit batches of titles into the database using this batch size.
IMPORT_BATCH_SIZE = 10000

# Minimum file size in bytes for subtitle files to be uploaded.
MIN_SUBTITLE_FILE_SIZE = 250

# Path to the directory containing subtitle files that need to be uploaded.
SUBTITLES_DIR = "./subtitles"

# Regular expression to match subtitle filenames.
SUBTITLE_FILE_PATTERN = re.compile(r"^([A-Za-z0-9_-]{11})\.(.+)\.srt$")

# Used to extract the language code from the subtitle filename for replacement.
LOCALE_PATTERN = re.compile(r"^(.+\..+\.)(.+)(\.srt)$")

# A set of languages that are supported by the TimedText namespace.
SUPPORTED_LANGUAGES = set(json.load(open("languages.json", "r")))

# File namespace ID.
NS_FILE = 6

SITE = "commons"
NS_TIMEDTEXT = 102

# SITE = "local"
# NS_TIMEDTEXT = 710


def console(msg: str, stderr=False) -> None:
    """Print a message to stdout."""

    msg_with_date = f"[{datetime.now().strftime('%Y-%m-%d %H:%M:%S')}] {msg}"

    if stderr:
        print(msg_with_date, file=sys.stderr)
    else:
        print(msg_with_date)


def error_msg(msg: str) -> None:
    """Print an error message to stderr in red."""

    console(f"\033[91m{msg}\033[0m", stderr=True)


def warning_msg(msg: str) -> None:
    """Print a warning message to stderr in yellow."""

    console(f"\033[93m{msg}\033[0m")


def success_msg(msg: str) -> None:
    """Print a success message to stdout in green."""

    console(f"\033[92m{msg}\033[0m")


def info_msg(msg: str) -> None:
    """Print an info message to stdout in blue."""

    console(f"\033[94m{msg}\033[0m")


def init_db() -> sqlite3.Connection:
    """Initialize the database that will store upload results between runs."""

    conn = sqlite3.connect("uploads.db")
    cursor = conn.cursor()

    try:
        # 'uploads' is used to keep track of uploads that have been attempted and
        # whether or not they have succeeded.
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS uploads (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                yt_id TEXT NOT NULL,
                title TEXT UNIQUE,
                lang TEXT NOT NULL,
                status TEXT NOT NULL,
                error TEXT,
                reason TEXT
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_uploads_yt_id ON uploads (yt_id)
            """
        )

        # 'videos' is used to help associate YouTube videos with their
        # corresponding page titles in the File namespace in Commons.
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS videos (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL UNIQUE,
                yt_id TEXT NOT NULL
            )
            """
        )
        cursor.execute(
            """
            CREATE INDEX IF NOT EXISTS idx_videos_yt_id ON videos (yt_id)
            """
        )

        # 'renames' is used to track renames that have been attempted and
        # whether or not they have succeeded. This is to workaround a bug where
        # some language codes weren't lowercased as they should have been.
        cursor.execute(
            """
            CREATE TABLE IF NOT EXISTS renames (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                previous_title TEXT NOT NULL UNIQUE,
                new_title TEXT NOT NULL UNIQUE,
                status TEXT NOT NULL,
                error TEXT
            )
            """
        )

        conn.commit()
    finally:
        cursor.close()

    return conn


def get_video(conn: sqlite3.Connection, yt_id: str) -> dict | None:
    """Fetch metadata for a YouTube video from the database."""

    cursor = conn.cursor()

    try:
        cursor.execute(
            "SELECT id, title, yt_id FROM videos WHERE yt_id = ? LIMIT 1",
            (yt_id,),
        )
        result = cursor.fetchone()
        if not result:
            return None

        return {
            "id": result[0],
            "title": result[1],
            "yt_id": result[2],
        }
    finally:
        cursor.close()


def get_upload(conn: sqlite3.Connection, yt_id: str, lang: str) -> dict | None:
    """Check if a video has already been uploaded."""

    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            SELECT id, title, lang, status, error, reason
            FROM uploads
            WHERE yt_id = ? AND lang = ?
            LIMIT 1
            """,
            (yt_id, lang),
        )
        result = cursor.fetchone()
        if not result:
            return None

        return {
            "id": result[0],
            "yt_id": yt_id,
            "title": result[1],
            "lang": result[2],
            "status": result[3],
            "error": result[4],
            "reason": result[5],
        }
    finally:
        cursor.close()


def record_upload(conn: sqlite3.Connection, upload: dict) -> None:
    """Record an upload attempt, whether successful or not."""

    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            INSERT INTO uploads (
                yt_id,
                title,
                lang,
                status,
                error,
                reason
            )
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                upload["yt_id"],
                upload["title"],
                upload["lang"],
                upload["status"],
                upload["error"],
                upload["reason"],
            ),
        )
        conn.commit()
    finally:
        cursor.close()


def record_rename(conn: sqlite3.Connection, rename: dict) -> None:
    """Record a rename attempt, whether successful or not."""

    cursor = conn.cursor()

    try:
        cursor.execute(
            """
            INSERT INTO renames (
                previous_title,
                new_title,
                status,
                error
            )
            VALUES (?, ?, ?, ?)
            """,
            (
                rename["previous_title"],
                rename["new_title"],
                rename["status"],
                rename["error"],
            ),
        )
        conn.commit()
    finally:
        cursor.close()


def timedtext_exists(site: BaseSite, title: str) -> bool:
    """Check if the given title already exists in the TimedText namespace."""

    if title.startswith("TimedText:"):
        title = title[10:]
    else:
        raise ValueError(f"Received invalid title in timedtext_exists: {title}")

    page = pywikibot.Page(site, title, ns=NS_TIMEDTEXT)
    return page.exists()


def file_exists(site: BaseSite, title: str) -> bool:
    """Check if the given title already exists in the File namespace."""

    if title.startswith("File:"):
        title = title[5:]
    else:
        raise ValueError(f"Received invalid title in file_exists: {title}")

    page = pywikibot.Page(site, title, ns=NS_FILE)
    return page.exists()


def rename_timedtext(site: BaseSite, previous_title: str, new_title: str) -> None:
    """Rename a TimedText title."""

    if previous_title.startswith("TimedText:"):
        previous_title = previous_title[10:]
    else:
        raise ValueError(
            f"Received invalid previous_title in rename_timedtext: {previous_title}"
        )

    if new_title.startswith("TimedText:"):
        new_title = new_title[10:]
    else:
        raise ValueError(f"Received invalid new_title in rename_timedtext: {new_title}")

    page = pywikibot.Page(site, previous_title, ns=NS_TIMEDTEXT)
    page.move(
        f"TimedText:{new_title}",
        "Automated rename of title with incorrect capitalization",
    )


def upload_timedtext(
    site: BaseSite, title: str, filepath: str, source_title: str
) -> None:
    """Upload a subtitles file to the TimedText namespace."""

    if title.startswith("TimedText:"):
        title = title[10:]
    else:
        raise ValueError(f"Received invalid title in upload_timedtext: {title}")

    if not source_title.startswith("File:"):
        raise ValueError(
            f"Received invalid file title in upload_timedtext: {source_title}"
        )

    with open(filepath, "r", encoding="utf-8") as f:
        page = pywikibot.Page(site, title, ns=NS_TIMEDTEXT)
        page.text = f.read()
        page.save(
            f"Import subtitles for [[{source_title}]]",
            minor=False,
            createonly=True,
            bot=True,
            watch="nochange",
        )


def get_timedtext_title(title: str, lang: str) -> str:
    """Generate the TimedText title for the given video and language."""

    if title.startswith("File:"):
        title = title[5:]
    else:
        raise ValueError(f"Received invalid title in get_timedtext_title: {title}")

    return f"TimedText:{title}.{lang}.srt"


def get_subtitles(subtitles: list[str] | None = None) -> Iterator[dict]:
    """Returns an iterator of subtitle files to upload."""

    if subtitles is None:
        for entry in os.scandir(SUBTITLES_DIR):
            if not entry.is_file():
                continue

            match = SUBTITLE_FILE_PATTERN.match(entry.name)
            if not match or match.group(2) not in SUPPORTED_LANGUAGES:
                continue

            if entry.stat().st_size < MIN_SUBTITLE_FILE_SIZE:
                continue

            yield {
                "path": entry.path,
                "yt_id": match.group(1),
                "lang": match.group(2),
            }
    else:
        for subtitle in subtitles:
            if not os.path.isfile(subtitle):
                continue

            match = SUBTITLE_FILE_PATTERN.match(os.path.basename(subtitle))
            if not match or match.group(2) not in SUPPORTED_LANGUAGES:
                continue

            # Skip the filesize check for manually specified subtitles.

            yield {
                "path": subtitle,
                "yt_id": match.group(1),
                "lang": match.group(2),
            }


def get_misnamed_titles(conn: sqlite3.Connection) -> Iterator[dict]:
    """Returns an iterator of titles that have been renamed incorrectly."""

    cursor = conn.cursor()

    try:
        # Execute a PRAGMA that makes LIKE queries case-insensitive.
        cursor.execute("PRAGMA case_sensitive_like=ON")

        # Query to find uploads with non-lowercase language codes that were
        # successfully uploaded and exclude any that already exist in the
        # renames table.
        cursor.execute(
            """
            SELECT u.id, u.yt_id, u.title, u.lang
            FROM uploads u
            LEFT JOIN renames r ON u.title = r.previous_title
            WHERE (
                u.lang != LOWER(u.lang)
                AND u.status = 'uploaded'
                AND u.title LIKE '%' || u.lang || '.srt'
                AND r.id IS NULL
            )
            """
        )

        results = cursor.fetchall()
        total = len(results)

        # Log how many eligible titles we've found.
        if total > 0:
            info_msg(f"Found {total} misnamed title(s) to fix")
        else:
            warning_msg("No misnamed titles found")

        # Yield the record's title and lang in a dict.
        for row in results:
            yield {
                "id": row[0],
                "yt_id": row[1],
                "previous_title": row[2],
                "new_title": re.sub(LOCALE_PATTERN, f"\\1{row[3].lower()}\\3", row[2]),
                "lang": row[3],
            }
    finally:
        cursor.close()


def validate_subtitles_lang(client: Anthropic, subtitle: dict) -> dict:
    """Validate the language of the given subtitles file using an LLM.

    Apparently some of the subtitles files I obtained from YouTube have
    mismatched language codes, probably due to user error. This function exists
    to skip those files for manual review later.
    """

    with open(subtitle["path"], "r", encoding="utf-8") as f:
        preview = f.read(300)

        try:
            message = client.messages.create(
                max_tokens=1024,
                system=(
                    f"Your purpose is to determine if the user-provided subtitles "
                    f"file (.srt) contains a language that aligns with the provided "
                    f"language code. Only the language needs to match. The region "
                    f"code, if present, can be an imperfect match. The target language must "
                    f"be present in a substantial portion of the file."
                    f"\n\n"
                    f"You MUST output a JSON object with the following keys: "
                    f"`found` (boolean), `failure_reason` (string|null), `detected_lang_code` (string). "
                    f"OUTPUT ONLY RAW JSON AND NOTHING ELSE. NO MARKDOWN."
                ),
                messages=[
                    {
                        "role": "user",
                        "content": f"LANGUAGE CODE: {subtitle['lang']}",
                    },
                    {
                        "role": "user",
                        "content": f"SUBTITLES FILE CONTENTS:\n{preview}",
                    },
                    # Hack to prevent the LLM from outputting markdown.
                    {
                        "role": "assistant",
                        "content": "{",
                    },
                ],
                # We don't need the full model for this simple task.
                model="claude-haiku-4-5-20251001",
            )
        except Exception as e:
            return {
                "found": False,
                "failure_reason": f"{e.__class__.__name__}: {e}",
                "detected_lang_code": None,
                "source": "code",
            }

        for block in message.content:
            if isinstance(block, TextBlock):
                try:
                    llm_response = json.loads("{" + block.text)  # Add it back
                    llm_response["source"] = "llm"

                    # In the event the LLM forgets to add the 'found' key, add
                    # it with a default value indicating failure so we can skip
                    # the file and check it again later.
                    if "found" not in llm_response:
                        llm_response["found"] = False

                    return llm_response
                except json.JSONDecodeError:
                    return {
                        "found": False,
                        "failure_reason": "JSONDecodeError",
                        "detected_lang_code": None,
                        "llm_response": block.text,
                        "source": "code",
                    }

    return {
        "found": False,
        "failure_reason": "No TextBlock found in Anthropic API message response.",
        "detected_lang_code": None,
        "source": "code",
    }


def upload(
    conn: sqlite3.Connection,
    automatic=False,
    dry_run=False,
    limit: int | None = None,
    subtitles: list[str] | None = None,
) -> None:
    """Upload subtitle files to Commons under the TimedText namespace."""

    if dry_run:
        warning_msg("DRY RUN MODE ENABLED. Skipping uploads.")

    site = pywikibot.Site(SITE, SITE)
    site.login()

    if "ANTHROPIC_API_KEY" not in os.environ:
        error_msg("Error: ANTHROPIC_API_KEY environment variable not set")
        sys.exit(1)

    client = Anthropic(api_key=os.environ["ANTHROPIC_API_KEY"])

    total_uploaded = 0
    total_skipped = 0
    total_failed = 0

    for subtitle in get_subtitles(subtitles=subtitles):
        total_processed = total_uploaded + total_skipped + total_failed
        if limit is not None and total_processed >= limit:
            break

        # Skip uploading of subtitles if they have already been uploaded.
        try:
            upload = get_upload(conn, subtitle["yt_id"], subtitle["lang"])
        except Exception as e:
            error_msg(
                f"Failed to find upload for video with ID {subtitle['yt_id']} "
                f"for language {subtitle['lang']} due to unexpected error: "
                f"{e.__class__.__name__}: {e}"
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": None,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "upload_uncaught_error",
                    "reason": f"{e.__class__.__name__}: {e}",
                },
            )
            continue

        if upload is not None:
            if not automatic:
                warning_msg(
                    f"Skipping upload for video with ID: {subtitle['yt_id']} "
                    f"for language: {subtitle['lang']} (we already uploaded or skipped)"
                )

            total_skipped += 1
            continue

        info_msg(f"Processing subtitle file: {subtitle['path']}")

        # Check if a Commons video is associated with the given YouTube ID. We
        # do this to prevent uploading TimedText for videos that don't exist.
        try:
            video = get_video(conn, subtitle["yt_id"])
        except Exception as e:
            error_msg(
                f"Failed to find video associated with ID {subtitle['yt_id']} "
                f"due to unexpected error: {e.__class__.__name__}: {e}"
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": None,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "video_uncaught_error",
                    "reason": f"{e.__class__.__name__}: {e}",
                },
            )
            continue

        if video is None:
            error_msg(
                f"Failed to find video associated with ID: {subtitle['yt_id']}",
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": None,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "video_not_found",
                    "reason": "Video not found",
                },
            )
            continue

        # Transform the File namespace title into a TimedText title for the
        # language that the subtitles are in.
        timedtext_title = get_timedtext_title(video["title"], subtitle["lang"].lower())

        # Validate that the subtitles file contains the expected language using
        # an LLM, since user error in mislabelling the language happens.
        try:
            validation = validate_subtitles_lang(client, subtitle)
        except Exception as e:
            error_msg(
                f"Failed to validate subtitles file for {subtitle['path']} due "
                f"to unexpected error: {e.__class__.__name__}: {e}"
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": timedtext_title,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "validation_uncaught_error",
                    "reason": f"{e.__class__.__name__}: {e}",
                },
            )
            continue

        if not validation["found"]:
            error_msg(
                f"Failed to validate subtitles file: {subtitle['path']}",
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": timedtext_title,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "validation_failed",
                    "reason": json.dumps(validation),
                },
            )
            continue

        # Ask the user if they want to upload the subtitles right before doing
        # it, after other cheap sanity checks have passed.
        if not automatic:
            answer = input(
                f"Upload subtitles for {subtitle['yt_id']} in "
                f"{subtitle['lang']} with title {timedtext_title}? [y/N] "
            )
            if answer.lower().strip() != "y":
                warning_msg("Skipping subtitles upload for this video.")
                total_skipped += 1
                continue

        # Check if the TimedText file already exists in Commons.
        try:
            subtitles_exist = timedtext_exists(site, timedtext_title)
        except Exception as e:
            error_msg(
                f"Failed to check if TimedText with title {timedtext_title} "
                f"exists on Commons due to unexpected error: "
                f"{e.__class__.__name__}: {e}"
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": timedtext_title,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "subtitles_exist_uncaught_error",
                    "reason": f"{e.__class__.__name__}: {e}",
                },
            )
            continue

        if subtitles_exist:
            warning_msg(
                f"Skipping upload for TimedText with title: {timedtext_title} "
                f"(already exists on Commons)"
            )
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": timedtext_title,
                    "lang": subtitle["lang"],
                    "status": "skipped",
                    "error": "subtitles_already_exist",
                    "reason": "Subtitles already exist on Commons",
                },
            )
            total_skipped += 1
            continue

        # Double-check that the file associated with the TimedText still
        # exists, so we can avoid uploading orphaned subtitles.
        try:
            has_file = file_exists(site, video["title"])
        except Exception as e:
            error_msg(
                f"Failed to check if File with title {video['title']} "
                f"exists on Commons due to unexpected error: "
                f"{e.__class__.__name__}: {e}"
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": timedtext_title,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "file_exists_uncaught_error",
                    "reason": f"{e.__class__.__name__}: {e}",
                },
            )
            continue

        if not has_file:
            error_msg(
                f"File with title: {video['title']} doesn't exist on Commons",
            )
            total_failed += 1
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": timedtext_title,
                    "lang": subtitle["lang"],
                    "status": "failed",
                    "error": "file_not_found",
                    "reason": "File not found",
                },
            )
            continue

        # Upload the subtitles to Commons if we're not in dry run mode.
        if not dry_run:
            console(
                f"Uploading subtitles at {subtitle['path']} to Commons at: "
                f"{timedtext_title}"
            )

            try:
                upload_timedtext(
                    site, timedtext_title, subtitle["path"], video["title"]
                )
            except Exception as e:
                error_msg(
                    f"Failed to upload subtitles for {subtitle['path']} to Commons "
                    f"due to unexpected error: {e.__class__.__name__}: {e}"
                )
                total_failed += 1
                record_upload(
                    conn,
                    {
                        "yt_id": subtitle["yt_id"],
                        "title": timedtext_title,
                        "lang": subtitle["lang"],
                        "status": "failed",
                        "error": "subtitles_upload_uncaught_error",
                        "reason": f"{e.__class__.__name__}: {e}",
                    },
                )
                continue

            # Record the upload in the database so that we don't attempt to
            # upload the subtitle again if the script is restarted.
            record_upload(
                conn,
                {
                    "yt_id": subtitle["yt_id"],
                    "title": timedtext_title,
                    "lang": subtitle["lang"],
                    "status": "uploaded",
                    "error": None,
                    "reason": None,
                },
            )
            success_msg("Successfully uploaded subtitles")
        else:
            console(
                f"Uploading subtitles at {subtitle['path']} to Commons at: "
                f"{timedtext_title} (DRY RUN)"
            )
            success_msg("Successfully uploaded subtitles")

        total_uploaded += 1

    total_processed = total_uploaded + total_skipped + total_failed

    console(
        f"Uploaded {total_uploaded} / {total_processed} subtitles ({total_skipped} skipped)"
    )


def fix_titles(
    conn: sqlite3.Connection,
    automatic=False,
    dry_run=False,
    limit: int | None = None,
) -> None:
    """Fix titles that have been renamed incorrectly."""

    if dry_run:
        warning_msg("DRY RUN MODE ENABLED. Skipping fixing of titles.")

    site = pywikibot.Site(SITE, SITE)
    site.login()

    total_fixed = 0
    total_processed = 0

    for misnamed_record in get_misnamed_titles(conn):
        if limit is not None and total_processed >= limit:
            break

        total_processed += 1

        if not automatic:
            answer = input(
                f"Rename {misnamed_record['previous_title']}\n"
                f"to     {misnamed_record['new_title']}? [y/N] "
            )
            if answer.lower().strip() != "y":
                warning_msg(f"Skipping fixing of {misnamed_record['previous_title']}")
                continue

        if timedtext_exists(site, misnamed_record["new_title"]):
            warning_msg(
                f"Skipping fixing of {misnamed_record['previous_title']} "
                f"(already fixed on Commons)"
            )
            if not dry_run:
                record_rename(
                    conn,
                    {
                        "previous_title": misnamed_record["previous_title"],
                        "new_title": misnamed_record["new_title"],
                        "status": "skipped",
                        "error": "title_already_fixed",
                    },
                )
            continue

        try:
            if not dry_run:
                rename_timedtext(
                    site,
                    misnamed_record["previous_title"],
                    misnamed_record["new_title"],
                )

            total_fixed += 1
        except Exception as e:
            error_msg(
                f"Failed to fix title {misnamed_record['previous_title']} due to "
                f"unexpected error: {e.__class__.__name__}: {e}"
            )
            if not dry_run:
                record_rename(
                    conn,
                    {
                        "previous_title": misnamed_record["previous_title"],
                        "new_title": misnamed_record["new_title"],
                        "status": "failed",
                        "error": f"{e.__class__.__name__}: {e}",
                    },
                )
            continue

        if not dry_run:
            record_rename(
                conn,
                {
                    "previous_title": misnamed_record["previous_title"],
                    "new_title": misnamed_record["new_title"],
                    "status": "fixed",
                    "error": None,
                },
            )
        success_msg(f"Fixed title {misnamed_record['previous_title']}")

    console(f"Fixed {total_fixed} / {total_processed} titles")


def import_video_titles(conn: sqlite3.Connection, filepath: str) -> None:
    """Import titles associated with YT videos from the given SQL file."""

    cursor = conn.cursor()

    try:
        with open(filepath, "r") as f:
            sql_script = f.read()

        cursor.executescript(sql_script)
        conn.commit()
    except FileNotFoundError:
        error_msg(f"Error: SQL file not found at '{filepath}'")
    except Exception as e:
        error_msg(f"An unexpected error occurred: {e}")
    finally:
        cursor.close()


def main() -> None:
    parser = ArgumentParser(
        description="Import and upload subtitle files to Wikimedia Commons"
    )
    subparsers = parser.add_subparsers(dest="command", required=True)

    # 'upload' subcommand.
    upload_parser = subparsers.add_parser(
        "upload",
        help="Upload subtitle files to Commons",
    )
    upload_parser.add_argument(
        "--automatic",
        action="store_true",
        required=False,
        default=False,
        help="Upload subtitles automatically without user confirmation",
    )
    upload_parser.add_argument(
        "--dry-run",
        action="store_true",
        required=False,
        help="Do not actually upload subtitle files",
    )
    upload_parser.add_argument(
        "--limit",
        type=int,
        required=False,
        help="Limit the number of subtitle files to upload",
    )
    upload_parser.add_argument(
        "--subtitles",
        type=str,
        nargs="+",
        required=False,
        help="List of subtitle files to upload subtitles for",
    )

    # 'fix-titles' subcommand.
    fix_titles_parser = subparsers.add_parser(
        "fix-titles",
        help="Fix titles that have been renamed incorrectly",
    )
    fix_titles_parser.add_argument(
        "--automatic",
        action="store_true",
        required=False,
        default=False,
        help="Fix titles automatically without user confirmation",
    )
    fix_titles_parser.add_argument(
        "--dry-run",
        action="store_true",
        required=False,
        help="Do not actually fix titles",
    )
    fix_titles_parser.add_argument(
        "--limit",
        type=int,
        required=False,
        help="Limit the number of titles to fix",
    )

    # 'import-video-titles' subcommand.
    import_video_titles_parser = subparsers.add_parser(
        "import-video-titles",
        help="Import video titles from an SQL file",
    )
    import_video_titles_parser.add_argument(
        "filepath",
        help="Path to the SQL file containing video titles",
    )

    args = parser.parse_args()
    conn = init_db()

    if args.command == "upload":
        upload(
            conn,
            automatic=args.automatic,
            dry_run=args.dry_run,
            limit=args.limit,
            subtitles=args.subtitles,
        )
    elif args.command == "fix-titles":
        fix_titles(
            conn,
            automatic=args.automatic,
            dry_run=args.dry_run,
            limit=args.limit,
        )
    elif args.command == "import-video-titles":
        import_video_titles(conn, args.filepath)


if __name__ == "__main__":
    main()
