import os
import duckdb, glob, os, time

T = os.environ["TAPE"]
c = duckdb.connect("base.db")
c.sql("set memory_limit='11GB'; set threads=4; set preserve_insertion_order=false")
c.sql(f"""create or replace table cat as select tid::int tid, token, condition_id, outcome_index::tinyint oi, outcome, sport, market_type mt, try_cast(line as double) line,
 try_cast(gs as bigint) gs, event_slug ev, try_cast(payout as double) payout from read_csv('{T}/catalogue.csv.gz',header=true,quote='"',escape='"',all_varchar=true)""")
c.sql(
    "create or replace table cond as select condition_id, row_number() over (order by min(tid)) cid from cat group by 1"
)
c.sql("create or replace table cat as select cat.*, cid::int cid from cat join cond using(condition_id)")
c.sql("create or replace table catg as select tid,gs from cat where gs is not null")
fs = sorted(glob.glob(T + "/fills-*"), key=lambda x: x)
t = time.time()
for i in range(0, len(fs), 25):
    b = fs[i : i + 25]
    o = f"pq/p{i // 25:03d}.parquet"
    if os.path.exists(o):
        continue
    c.sql(f"""copy (select ts, block*1000000+log_index seq, (hash(wallet)>>1)::bigint w, role, side, tid::int tid, usdc::float usdc, shares::float sh from read_csv({b},header=true,
     columns={{'ts':'BIGINT','block':'BIGINT','log_index':'INTEGER','ex':'VARCHAR','wallet':'VARCHAR','role':'VARCHAR','side':'VARCHAR','tid':'BIGINT','usdc':'DOUBLE','shares':'DOUBLE','fee':'DOUBLE'}})
     join catg using(tid) where shares>0 and ts<gs) to '{o}' (format parquet, compression zstd)""")
    print(i, round(time.time() - t), os.path.getsize(o) / 1e6, flush=True)
