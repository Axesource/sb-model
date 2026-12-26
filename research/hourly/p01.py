"""The raw tape as parquet, pre-game trades of games since June 27. usage: p01.py fills|pfills <out folder> [first block]"""
import duckdb,glob,os,sys,time
T=os.environ['TAPE']; pre=sys.argv[1]; out=sys.argv[2]
os.makedirs(out,exist_ok=True); t=time.time()
c=duckdb.connect(); c.sql("set threads=4; set memory_limit='10GB'; set preserve_insertion_order=false")
c.sql(f"""create table cat as select tid::int tid, try_cast(gs as bigint) gs from read_csv('{T}/catalogue.csv.gz',header=true,quote='"',escape='"',all_varchar=true) where try_cast(gs as bigint)>=1782600000""")  # games from Jun 27 23:00 UTC
fs=sorted(f for f in glob.glob(f'{T}/{pre}-*') )
if pre=='fills': fs=[f for f in fs if int(f.split('-')[1])>=int(sys.argv[3] if len(sys.argv)>3 else 0)]
for i in range(0,len(fs),24):
    o=f'{out}/p{i//24:03d}.parquet'
    if os.path.exists(o) and pre=='fills': continue
    c.sql(f"""copy (select ts, block*1000000+log_index seq, wallet, role='t' tk, side='B' buy, tid::int tid, usdc::float usdc, shares::float sh, fee::float fee, gs from read_csv({fs[i:i+24]},header=true,
     columns={{'ts':'BIGINT','block':'BIGINT','log_index':'INTEGER','ex':'VARCHAR','wallet':'VARCHAR','role':'VARCHAR','side':'VARCHAR','tid':'BIGINT','usdc':'DOUBLE','shares':'DOUBLE','fee':'DOUBLE'}})
     join cat using(tid) where shares>0 and ts<gs and ts>=1781000000) to '{o}' (format parquet, compression zstd)""")
print(len(fs),time.time()-t)
