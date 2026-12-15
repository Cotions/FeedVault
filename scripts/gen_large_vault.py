#!/usr/bin/env python3
"""A synthetic vault the shape of a real archive, for performance work.

    backend/venv/bin/python scripts/gen_large_vault.py DIR [--posts 40000] [--people 75]
        [--sources 200] [--links 76] [--trash 600] [--restore 2] [--tags]

make_demo.py --large with a real library's proportions (as measured on one
in December 2026): some 40,000 posts and 80,000 media files, 75 people
(the first ones holding the busiest accounts, thousands of posts each),
200 sources tied to accounts as their last sync left them (none
scheduled), 76 links, no tags, and a trash with a history (posts trashed
in batches of 50, a few batches put back). The index is built through the
backend's own migrations and scanner, as the app builds it.

Everything is invented and written under DIR, which must be new, empty or a
vault make_demo.py made (its .feedvault-demo marker). Nothing reads your
library or database; nothing is downloaded (the tools are the fakes).
About 50 s and 1 GB for the default size. Start the backend on it with a
free port (never 3380 or 3389):

    FEEDVAULT_CONFIG=DIR/config.json FEEDVAULT_PORT=3471 FEEDVAULT_NO_BROWSER=1 \\
        backend/venv/bin/python backend/app.py

scripts/bench_api.py times the pages' calls on it.
"""
import argparse
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import large_vault  # noqa: E402
import make_demo  # noqa: E402


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("dir")
    ap.add_argument("--posts", type=int, default=40_000)
    ap.add_argument("--people", type=int, default=75)
    ap.add_argument("--sources", type=int, default=200)
    ap.add_argument("--links", type=int, default=76)
    ap.add_argument("--trash", type=int, default=600, help="posts moved to the trash, 50 at a time")
    ap.add_argument("--restore", type=int, default=2, help="trashed batches put back")
    ap.add_argument("--tags", action="store_true", help="add the --large tags (a real library may have none)")
    a = ap.parse_args(argv)
    if a.posts < 1 or a.people < 1 or min(a.sources, a.links, a.trash, a.restore) < 0:
        ap.error("counts must not be negative, and --posts and --people at least 1")
    if a.sources > large_vault.ACCOUNTS:
        ap.error(f"--sources: at most {large_vault.ACCOUNTS} (one per account)")
    large_vault.SHAPE.update(people=a.people, tags=a.tags, collections=0 if not a.tags else 15, links=a.links,
                             sources=a.sources, trash=a.trash, restore=a.restore)
    sys.argv = [os.path.join(HERE, "make_demo.py"), "--large", str(a.posts), a.dir]
    make_demo.main()


if __name__ == "__main__":
    main()
