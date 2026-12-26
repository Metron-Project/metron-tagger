# 📰 Metron-Tagger News

## v5.4.1

## 🐛 Bug Fixes

- A connection to Metron that drops partway through a response no longer stops
  the run with a traceback; the error is reported and tagging continues. This
  was fixed in mokkari 5.4.1. (#311)
- Removing duplicate pages with `--comicinfo` now keeps the page types,
  bookmarks and other details of the remaining pages in ComicInfo.xml, instead
  of resetting them. (#309)
- Declining to remove duplicate pages no longer leads to being asked to update
  ComicInfo.xml, which reset its page list. Only comics that had pages removed
  are updated. (#309)
- A malformed ComicInfo.xml is now reported and left as it is after duplicate
  pages are removed, instead of being overwritten with empty metadata. (#304)
- Steps that run after `--export-to-cbz --delete-original`, such as tagging,
  renaming and sorting, now use the new CBZ files instead of failing on the
  deleted originals. (#304)

## 🧰 Maintenance

- Require mokkari 5.4.1 or later and darkseid 10.0.1 or later. (#303, #311)
- Run lint in CI, and remove ESLint and other unused development tooling. (#305,
  #306, #308)
- Internal refactoring and more tests. (#307, #310)

## v5.4.0

## 🚀 Features

- The filename search now searches on the series and title together, so a
  filename like `Star Wars - The Fall of Kylo Ren 004` finds "Star Wars: The
  Fall of Kylo Ren" instead of every Star Wars #4. If that finds nothing, or no
  result's cover matches, it falls back to the series alone, and matches from
  the series and title search are listed first. A title after the issue number
  (`Batman v3 050 - The Wedding`) is treated as a story title and isn't
  searched. @bpepple (#299)

## 🐛 Bug Fixes

- `HC` and `TPB` are now dropped from series names only as whole words, so a
  series like `TECHCORPS` is searched as it is. (#299)

## 🧰 Maintenance

- Require mokkari 5.2.0 or later, and search by cover hash with its
  `issues_by_cover_hash()`. (#300)
- Update dependencies. (#301)

## v5.3.0

## 🚀 Features

- Search by cover hash before falling back to filename search @bpepple (#294)
- Options that need `--comicinfo` and/or `--metroninfo` (`--missing`,
  `--delete`, `--online`, `--id`, `--validate`) now stop with a usage error
  before anything runs, instead of exiting partway through a run. The exit
  status is now 2.

## 🐛 Bug Fixes

- Online tagging now finds a Metron ID stored only in a comic's ComicInfo.xml
  when its MetronInfo.xml has no ID. This was caused by a darkseid caching bug
  ([darkseid#267](https://github.com/Metron-Project/darkseid/issues/267)), fixed
  in darkseid 10.0.0.
- Pressing Ctrl-C at the API token or sort directory prompt no longer saves
  `None` as that setting. A `None` saved by an earlier version is cleared when
  the settings load, so you're asked for the token again.
- Fix a crash after tagging an issue whose series has no format.
- `--migrate` no longer stops at the first invalid comic; it skips it and
  migrates the rest.
- Duplicate page removal could group one comic's pages under another comic whose
  path contained the first one's (for example, `a.cbz` and `ba.cbz`).
- A comic with malformed metadata XML is renamed and sorted using its other
  metadata format, instead of from empty metadata, and `--migrate` reports a
  malformed ComicInfo.xml instead of migrating it as an empty MetronInfo.xml.
- Online tagging no longer crashes with a traceback when Metron returns a
  non-standard HTTP status, such as Cloudflare's 520–524; the error is reported
  and tagging continues.
- Tagging an issue from a Hardcover series now shows it as a collection; only
  Metron's old "Hard Cover" name was recognized.
- When online tagging stops (an authentication error, or declining to wait out a
  rate limit), you're no longer asked to choose between the multiple matches
  found so far, since each choice needs another API request.
- A re-tag that fails is no longer also reported as "has not been modified since
  last tagging".
- An authentication error (HTTP 401) now says to check your API token, rather
  than a username and password.
- A setting with an invalid value now uses its default. For example, an
  unrecognized `rename_use_smart_string_cleanup` value used to turn smart
  cleanup off; it now leaves it on, the default.

## 🧰 Maintenance

- Require darkseid 10.0.0 or later.
- Drop the pandas dependency.
- Internal refactoring, more tests, and type checking with pyright.

## v2.5.1

## 🚀 Features

- Fix User Matching Interaction @bpepple (#138)

## 🐛 Bug Fixes

- Ignore `Corrupt EXIF data` warnings @bpepple (#137)

## v2.5.0

## 🚀 Features

- Add imprint support @bpepple (#135)

## 🧰 Maintenance

- v2.5.0 @bpepple (#136)

## v2.4.0

## 🚀 Features

- Add New Format Name to mapping in FileRenamer class @bpepple (#132)
- Update for Hardcover Naming Change @bpepple (#131)

## 🧰 Maintenance

- v2.4.0 @bpepple (#134)
- Update Project Dependencies @bpepple (#133)

## v2.3.2

## 🧰 Maintenance

- Performance Refactoring @bpepple (#128)
- Bump certifi from 2024.6.2 to 2024.7.4 @dependabot (#129)

## v2.3.1

## 🧰 Maintenance

- Bump minimum version of comicfn2dict.
- Add Tests \& Docstrings @bpepple (#126)
- Refactoring @bpepple (#124)

## v2.3.0

## 🚀 Features

- Handle Renaming of Digital Comics @bpepple (#122)
- Remove Oddball Rename Tokens @bpepple (#120)
- Remove Non-Valid Metadata @bpepple (#119)

## 🧰 Maintenance

- Type Annotation Fixes @bpepple (#118)
- Bump requests from 2.31.0 to 2.32.0 @dependabot (#121)
- Bump idna from 3.6 to 3.7 @dependabot (#117)

## v2.2.4

### 🐛 Bug Fixes

- Fix Tagging Bug with Existing `ComicInfo.xml` @bpepple (#114)
- Fix bug in duplicate image detection when attempting to hash a bad image.
  (#105)

### 🧰 Maintenance

- Update Pillow and Other Deps @bpepple (#115)
- Bump actions/cache from 2 to 4 @dependabot (#111)
- Bump actions/checkout from 2 to 4 @dependabot (#107)
- Bump release-drafter/release-drafter from 5 to 6 @dependabot (#110)
- Bump github/codeql-action from 1 to 3 @dependabot (#109)
- Bump JRubics/poetry-publish from 1.17 to 2.0 @dependabot (#108)
- Bump actions/setup-python from 2 to 5 @dependabot (#106)

## v2.2.3

### Changes

### 🧰 Maintenance

- Update minimum required version of `comicfn2dict`.
- Rework project files to use a Makefile for development.

## v2.2.2

### Changes

### 🐛 Bug Fixes

- Strip commas and `&` from series name @bpepple (#103)
