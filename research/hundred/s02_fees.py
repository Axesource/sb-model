import os
import duckdb

c = duckdb.connect()
c.sql("set memory_limit='3GB'; set threads=2")
import glob

fs = sorted(glob.glob(os.environ["TAPE"] + "/fills-*"))
c.sql(f"""copy (select tid::int tid, max(fee/nullif(shares*(usdc/shares)*(1-usdc/shares),0)) r, median(fee/nullif(shares*(usdc/shares)*(1-usdc/shares),0)) md, count(*) n from read_csv({fs[::1]},header=true,
     columns={{'ts':'BIGINT','block':'BIGINT','log_index':'INTEGER','ex':'VARCHAR','wallet':'VARCHAR','role':'VARCHAR','side':'VARCHAR','tid':'BIGINT','usdc':'DOUBLE','shares':'DOUBLE','fee':'DOUBLE'}})
     where role='t' and shares>0 and usdc/shares between 0.05 and 0.95 group by 1) to 'fee.parquet' (format parquet)""")
print(c.sql("select round(md,3) md,count(*) from 'fee.parquet' group by 1 order by 2 desc limit 10"))
