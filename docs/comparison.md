# Comparison with other admins

We ran the same admin pages of six Python admin tools against one PostgreSQL database and
measured how long they take. This page shows the results, including the places where
HyperAdmin is slower.

The harness is in the repository under `benchmarks/admin-comparison/`. You can run it yourself:
it needs `uv` and Docker.

## What was measured

| | |
|---|---|
| Tools | HyperAdmin 1.0.0, SQLAdmin 0.32.0, Starlette-Admin 1.0.4, FastAdmin 0.10.0, Flask-Admin 2.2.1, Django admin 6.1.3 |
| Data | A `product` table with 1, 10 or 50 million rows, with foreign keys to `supplier` (600 rows) and `warehouse` (5 rows), and a `movement` table a quarter of its size that points at `product` |
| Indexes | The same for every tool: primary keys, SKU, a trigram index on the name, the date, and the foreign keys |
| Database | PostgreSQL 17 in Docker, on the same machine |
| App | One uvicorn worker per tool, login on, page size 25, the supplier shown as a list column |
| Load | 20 users at once |
| Machine | Apple M3 Pro, 11 CPUs; Docker had 9 CPUs and 12.5 GB of memory (6.7 GB for the 1 million row run) |
| Date | 2 to 4 December 2026 |

Before each measurement the harness sends the request once and checks the answer against the
database: the right rows, the right total, the saved values. A page that shows the wrong rows is
not measured.

Each tool is set up with the fast options its own documentation describes. Every setting that is
not a default is listed in `benchmarks/admin-comparison/apps/CONFIG.md`.

## Table 1: response time as the table grows

Each of the 20 users waits 0.2 to 0.6 seconds between actions, so every tool gets the same load
of about 45 actions per second. The figure is the p95 response time: 95 of 100 requests were
faster. Lower is better.

| Function | Rows | HyperAdmin | SQLAdmin | Starlette-Admin | FastAdmin | Flask-Admin | Django admin |
|---|---:|---:|---:|---:|---:|---:|---:|
| List, first page | 1M | 49 ms | 120 ms | 200 ms | 76 ms | 34 ms | 69 ms |
| | 10M | 50 ms | 1.2 s | 730 ms | 1.2 s | 36 ms | 690 ms |
| | 50M | 51 ms | 8.3 s | 5.8 s | 7.4 s | 38 ms | 5.0 s |
| List, page at half the table | 1M | 89 ms | 170 ms | 390 ms | 110 ms | 140 ms | 190 ms |
| | 10M | 90 ms | 1.3 s | 1.0 s | 1.3 s | 140 ms | 1.0 s |
| | 50M | 98 ms | 8.9 s | 5.7 s | 8.1 s | 140 ms | 5.8 s |
| Sort by an indexed column | 1M | 50 ms | 130 ms | 200 ms | 78 ms | 37 ms | 84 ms |
| | 10M | 51 ms | 1.3 s | 760 ms | 1.2 s | 34 ms | 690 ms |
| | 50M | 51 ms | 41 s | 5.7 s | 44 s | 36 ms | 5.8 s |
| Filter by foreign key | 1M | 57 ms | 81 ms | not supported | 38 ms | 44 ms | 62 ms |
| | 10M | 62 ms | 160 ms | not supported | 96 ms | 42 ms | 61 ms |
| | 50M | 61 ms | 1.9 s | not supported | 1.3 s | 39 ms | 66 ms |
| Filter by date range | 1M | 54 ms | 110 ms | 180 ms | failed | 42 ms | 72 ms |
| | 10M | 55 ms | 270 ms | 170 ms | failed | 41 ms | 75 ms |
| | 50M | 59 ms | 3.7 s | 180 ms | failed | 40 ms | 81 ms |
| Substring search | 1M | 49 ms | 75 ms | 100 ms | 36 ms | 38 ms | 61 ms |
| | 10M | 56 ms | 96 ms | 160 ms | 39 ms | 48 ms | 69 ms |
| | 50M | 20 s | 21 s | 27 s | 20 s | 33 s | 31 s |
| Sort by a column with no index | 1M | 94 ms | 1.4 s | 600 ms | 1.4 s | 440 ms | 580 ms |
| | 10M | 2.0 s | 19 s | 10 s | 20 s | 9.4 s | 10 s |
| | 50M | 15 s | failed | 39 s | failed | 37 s | 49 s |

The pages that work on one row do not depend on the table size. At 1 and 10 million rows the
detail page, edit and save, create and delete took 16 to 41 ms in every tool. Sign in took
120 ms in HyperAdmin and 57 to 66 ms in the others.

What the table shows:

- **Lists, the indexed sort and the filters.** HyperAdmin takes the same time at 50 million rows
  as at 1 million. For an unfiltered list of 100,000 rows or more it shows the database's
  estimate of the total, marked `~`, and does not count the rows. SQLAdmin, Starlette-Admin,
  FastAdmin and Django admin count all rows on every request, so their list pages take seconds
  at 10 million rows and more.
- **Flask-Admin** is as fast as HyperAdmin on these pages, and a few milliseconds faster. It
  runs with its documented fast pager, which shows no total at all.
- **Substring search** is slow in every tool at 50 million rows, HyperAdmin included. The
  database estimates far more matches than there are, so for "the first 25 matches by id" it
  reads the table in id order and skips the trigram index. This is a known limit of HyperAdmin
  1.0.0.
- **Sorting by a column with no index** is slow in every tool on a large table. HyperAdmin is
  the fastest of the six and still takes 15 seconds at 50 million rows. Add an index to a
  column you let users sort by.

## Table 2: throughput at full load

The same 20 users with no waiting time, on 1 million rows. Each tool gets as many requests as
it can answer. The figure is completed actions per second, with the p95 response time in
brackets. Higher is better.

| Function | HyperAdmin | SQLAdmin | Starlette-Admin | FastAdmin | Flask-Admin | Django admin |
|---|---:|---:|---:|---:|---:|---:|
| List, first page | 96 (260 ms) | 64 (370 ms) | 46 (630 ms) | 113 (200 ms) | 168 (150 ms) | 64 (420 ms) |
| List, page at half the table | 84 (300 ms) | 55 (430 ms) | 38 (710 ms) | 87 (280 ms) | 68 (420 ms) | 45 (550 ms) |
| Sort by an indexed column | 94 (260 ms) | 58 (410 ms) | 46 (640 ms) | 111 (200 ms) | 168 (160 ms) | 58 (450 ms) |
| Sort by a column with no index | 73 (340 ms) | 14 (1.8 s) | 27 (1.1 s) | 14 (1.8 s) | 33 (910 ms) | 28 (1.0 s) |
| Substring search | 102 (250 ms) | 65 (370 ms) | 60 (500 ms) | 217 (110 ms) | 186 (150 ms) | 71 (340 ms) |
| Filter by foreign key | 87 (290 ms) | 65 (370 ms) | not supported | 189 (120 ms) | 167 (160 ms) | 69 (390 ms) |
| Filter by date range | 92 (270 ms) | 54 (450 ms) | 50 (580 ms) | failed | 163 (160 ms) | 64 (430 ms) |
| Detail page | 393 (72 ms) | 482 (52 ms) | 448 (60 ms) | 549 (51 ms) | 607 (46 ms) | 178 (140 ms) |
| Edit and save | 140 (94 ms) | 177 (76 ms) | 208 (70 ms) | 246 (56 ms) | 207 (67 ms) | 115 (110 ms) |
| Create | 162 (83 ms) | 413 (42 ms) | 237 (79 ms) | 460 (57 ms) | 259 (55 ms) | 128 (100 ms) |
| Delete | 852 (38 ms) | 737 (38 ms) | 559 (59 ms) | 595 (47 ms) | 306 (95 ms) | 275 (110 ms) |

Resource use during this run (the highest value seen in each 60 second measurement):

| | HyperAdmin | SQLAdmin | Starlette-Admin | FastAdmin | Flask-Admin | Django admin |
|---|---:|---:|---:|---:|---:|---:|
| App memory | 166–170 MiB | 215–222 MiB | 225–237 MiB | 220–222 MiB | 226–228 MiB | 210–248 MiB |
| Database CPU, list first page | 13 % | 331 % | 239 % | 644 % | 14 % | 283 % |
| Database CPU, sort with no index | 573 % | 899 % | 905 % | 906 % | 912 % | 900 % |

100 % is one CPU core.

What the table shows:

- **HyperAdmin is slower on forms.** It completes fewer creates and saves per second than the
  other FastAPI tools, and fewer detail pages. Its app process is at its CPU limit on these
  pages, so the time goes into HyperAdmin's own work per request.
- **HyperAdmin answers more list pages** than SQLAdmin, Starlette-Admin and Django admin, uses
  the least memory, and puts almost no load on the database for a list.
- **Flask-Admin and FastAdmin answer the most list pages.** Flask-Admin runs each request on
  one of 15 threads and shows no total. FastAdmin returns JSON for a React page and renders no
  HTML on the server.

## Read this before you quote a number

- **The tools do not show the same page.** FastAdmin is measured through the JSON API its
  React page calls. Flask-Admin shows no total. HyperAdmin shows an estimated total on large
  unfiltered lists. The other three count exactly.
- **Two cells are empty because of the tool.** FastAdmin 0.10.0 answers with an error when a
  list is filtered by a date. Starlette-Admin 1.0.4 has no built-in filter by a related record.
- **Failed cells at 50 million rows.** SQLAdmin and FastAdmin answered with errors on the sort
  with no index: their requests waited more than 30 seconds for a database connection.
- **Sign in.** HyperAdmin's built-in login checks the password hash on the event loop, so
  sign-ins at the same moment wait for each other. The other FastAPI tools have no built-in
  user table; their login was written for the benchmark and checks the hash in a worker thread.
- **One machine.** The app, the database and the load generator ran on the same laptop. The
  numbers compare the tools with each other on this machine. They do not predict your server.
- **How often each cell was measured.** At 1 and 10 million rows every function ran twice for
  60 seconds and the second run counts. At 50 million rows the seven functions in table 1 ran
  once.
- **Quiet machine.** Before every measurement the harness waits until the host is at least
  85 % idle for 60 seconds. The first two tools of the 1 million row run also needed a load
  average under 2; all later runs allowed a load average up to 4.
- **Memory at 50 million rows.** The table and its indexes are larger than the database's
  256 MB buffer, so some time is spent reading from disk.

## Run it yourself

```bash
uv sync --all-extras

# 1 million rows, the method of table 1
uv run python benchmarks/admin-comparison/run.py

# 50 million rows, the functions that depend on the table size, measured once
uv run python benchmarks/admin-comparison/run.py --rows 50000000 --repeats 1 --keep-seed \
    --functions list_first,list_deep,sort_indexed,sort_unindexed,search,filter_fk,filter_date

# Full load, no waiting time (table 2)
uv run python benchmarks/admin-comparison/run.py --wait 0,0 --delete-pool 100000
```

`--keep-seed` keeps the seeded database in a Docker volume, so the next run with the same
number of rows does not seed again. Seeding 50 million rows takes about 25 minutes and needs
about 40 GB of free disk in Docker.

If you maintain one of these tools and a setting here is unfair to it, please open an issue. We
will fix the setup and measure again.
