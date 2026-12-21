# Recorded API responses

Fixtures here are real responses, scrubbed, committed one file per mapping. Every other fixture
in the test suite is written by hand from the same spec the generator reads, so a generator
mistake and its test agree. A recording does not.

`tests/unit/cache/test_recorded_responses.py` parses each `<api>/<MappingName>.json` with its
registered mapping and fails on any validation error. With no recordings it skips.

## How to record

1. Pick a mapping, for example `DiiUsersresponse`. Its `api_endpoint` is the request to make.
2. Make one read-only `GET` against a system you may record from (never POST, PATCH or DELETE).
   Save the raw body unchanged to a scratch file outside the repository:

   ```bash
   curl -s -u "$USER:$PASS" "https://<host>/api/<endpoint>" > /path/outside/repo/raw.json
   ```

3. Scrub it. The scrubber replaces names, hostnames, IPv4 and IPv6 addresses, MACs, serials,
   UUIDs, e-mail addresses, WWNs and IQNs with consistent fakes and keeps keys, nesting, types,
   nulls and list lengths:

   ```bash
   uv run python tools/scripts/scrub_recording.py /path/outside/repo/raw.json \
       -o tests/fixtures/recorded/<api>/<MappingName>.json
   ```

4. Read the scrubbed file before committing: free text (comments, descriptions, paths, share
   names under keys the scrubber does not know) can still hold something private. Edit by hand
   or leave the file out. Delete the raw file.
5. Run `uv run pytest tests/unit/cache/test_recorded_responses.py`.

The file holds the whole response body as the endpoint returned it, envelope included, so the
test exercises `records_path` too. `<api>` is the mapping's `api_type`.
