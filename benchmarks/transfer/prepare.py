"""Prepare the temporal split without exposing any evaluation outcome to selection."""

import hashlib
import json
import sys
from pathlib import Path

import duckdb

language = sys.argv[1]
if language not in {"Python", "Java", "C"}:
    raise ValueError("Choose Python, Java or C")
out = Path("prepared-" + language.lower())
out.mkdir(exist_ok=False)
db = duckdb.connect()
db.execute("SET threads=4")
db.execute("SET memory_limit='3GB'")
meta = json.loads(Path("source.json").read_text("utf8"))
assert meta["sha"] == "1e28cfa9f8eb2df763ad2514af11afd6e92dd07a"
names = {"Python", language}
if language == "C":
    names.add("Java")
parts = {
    v["rfilename"]: v for v in meta["siblings"] if v["rfilename"].split("/")[0] in names
}
assert set(parts) == {
    p.as_posix().removeprefix("raw/")
    for n in names
    for p in Path("raw", n).glob("*.parquet")
}
for item in parts.values():
    with Path("raw", item["rfilename"]).open("rb") as h:
        assert hashlib.file_digest(h, "sha256").hexdigest() == item["lfs"]["sha256"]
exclusion = (
    "ANTI JOIN (select distinct u_id from read_parquet('raw/Python/*.parquet')) using(u_id)"
    if language == "Java"
    else ""
)
if language == "C":
    exclusion = (
        "ANTI JOIN (select distinct u_id from "
        "read_parquet(['raw/Python/*.parquet','raw/Java/*.parquet'])) using(u_id)"
    )
db.execute(
    f"""CREATE TEMP VIEW raw AS SELECT u_id, p_id, cast(date as bigint) t,s_id,status FROM read_parquet('raw/{language}/*.parquet') {exclusion}"""
)
n, distinct_n, users, problems = db.execute(
    "select count(*),count(distinct s_id),count(distinct u_id),count(distinct p_id) from raw"
).fetchone()
assert n == distinct_n
print(n, users, problems)
db.execute("""CREATE TEMP TABLE firsts AS
 SELECT u_id, p_id,t,s_id,status, duplicates,
 row_number() over(partition by u_id order by t,s_id) as i,
 count(*) over(partition by u_id,t) as simultaneous
 FROM (select *, count(*) over(partition by u_id,p_id,t) as duplicates from raw
       qualify row_number() over(partition by u_id,p_id order by t,s_id)=1)""")
db.execute("""CREATE TEMP TABLE cohort AS
 WITH moments AS (
   SELECT u_id, max(t) filter (i=12) as cutoff, max(t) filter (i=13) as event_time,max(simultaneous) as tie
   FROM firsts WHERE i<=13 GROUP BY u_id
 )
 SELECT *,case when event_time is null then 'short' when tie>1 or cutoff=event_time then 'ambiguous'
 when event_time<epoch(date '2020-01-01') then 'train'
 when cutoff>=epoch(date '2020-01-01') and event_time<epoch(date '2020-06-01') then 'dev'
 when cutoff>=epoch(date '2020-06-01') then 'test' else 'cross' end as cohort
 FROM moments""")
print(
    db.execute(
        "select cohort,count(*) from cohort group by cohort order by cohort"
    ).fetchall()
)
print(
    "distinct training tasks",
    db.execute(
        "select count(distinct p_id) from firsts join cohort using(u_id) where cohort='train' and i<=13"
    ).fetchall(),
)

# Hash unique user ids as study-local keys; only select metadata. No code or language tokens.
db.execute("""CREATE TEMP VIEW person AS
SELECT sha256('pp-20261212|'||u_id)[:20] as uid, p_id, i, t, cutoff, event_time, cohort, 
    case when duplicates>1 then null when status='Accepted' then 1
         when status in ('Time Limit Exceeded','Runtime Error','WA: Presentation Error','Memory Limit Exceeded',
                         'Wrong Answer','Compilation Error','Compile Error','Output Limit Exceeded') then 0 end as y
 FROM firsts JOIN cohort USING(u_id) WHERE cohort IN ('train','dev','test')""")
for split in ["train", "dev", "test"]:
    db.execute(f"""COPY (select uid,i,p_id,t,y from person where cohort='{split}' and i<=12 order by uid,i)
               TO '{out}/{split}-pool.csv' (header)""")
    db.execute(f"""COPY (select uid,i,p_id,t,y from person where cohort='{split}' and i=13 order by uid)
               TO '{out}/{split}-target.csv' (header)""")
    db.execute(f"""COPY (select uid,i,p_id,t,y from person where cohort='{split}' and t>=cutoff+604800 and t<cutoff+1209600
               qualify row_number() over(partition by uid order by t,i)=1 order by uid)
               TO '{out}/{split}-week.csv' (header)""")
print(
    "training statuses",
    db.execute(
        "select status,count(*) from firsts join cohort using(u_id) where cohort='train' and i<=13 group by status"
    ).fetchall(),
)
