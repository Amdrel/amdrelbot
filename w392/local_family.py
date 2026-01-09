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

"""Family module for local MediaWiki instance."""

from pywikibot import family


class Family(family.Family):
    """Family class for local MediaWiki wiki."""

    name = "local"

    langs = {
        "local": "wiki.docker.internal:8080",
    }

    def protocol(self, code):
        """Return the protocol for this family."""
        return "http"

    def scriptpath(self, code):
        """Return the script path for this family."""
        return "/w"

    def path(self, code):
        """Return the article path for this family."""
        return "/wiki/$1"

    def apipath(self, code):
        """Return the API path for this family."""
        return "/w/api.php"

    def version(self, code):
        """Return the version for this family."""
        return "1.43.0-alpha"

    def interface(self, code):
        """Return interface type for this family (supports API)."""
        return "DataSite"
