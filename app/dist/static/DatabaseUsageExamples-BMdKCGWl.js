import{_ as S,B as f,j as R,o as l,c as E,a as r,t as _,g as w,b as x,e as N,l as D,k as A,I,F as L,r as B,p as h,n as v,U as k,f as m,h as b,i as T,T as H}from"./index-DC7vgHXf.js";function O({kind:e="business",connectionId:n="business_db",dialect:c="postgresql"}={}){if(e==="platform")return U();const u=JSON.stringify(String(n||"business_db")),t=c==="clickhouse",a=y=>`from app.common.database import NewDB

with NewDB(${u}) as db:
${g(y)}`,i="仅在隔离的测试业务库运行写入示例，先创建 demo_db_usage 表；重复插入前请更换示例 ID。",p=t?"CREATE TABLE IF NOT EXISTS demo_db_usage (id UInt64, status String) ENGINE = MergeTree ORDER BY id":"CREATE TABLE IF NOT EXISTS demo_db_usage (id INTEGER PRIMARY KEY, status VARCHAR(40))",d=t?"ALTER TABLE demo_db_usage UPDATE status = :status WHERE id = :id SETTINGS mutations_sync = 1":"UPDATE demo_db_usage SET status = :status WHERE id = :id",s=t?"ALTER TABLE demo_db_usage DELETE WHERE id = :id SETTINGS mutations_sync = 1":"DELETE FROM demo_db_usage WHERE id = :id",o=[{id:"setup",title:"准备测试表",description:"一次性准备以下示例使用的独立表，不操作平台系统表。",code:a(`db.execute(${JSON.stringify(p)})`),note:i},{id:"query",title:"查询",description:"参数由驱动绑定；as_dict=True 返回字典列表。",code:a(`rows = db.query(
    "SELECT id, status FROM demo_db_usage WHERE id = ?",
    (1,),
    as_dict=True,
)
print(rows)`),note:"值用参数传入，不使用字符串拼接。表名、列名不能作为值参数绑定，动态标识符必须使用白名单。"},{id:"insert",title:"新增",description:"单条写入成功后自动提交。",code:a(`affected = db.execute(
    "INSERT INTO demo_db_usage (id, status) VALUES (:id, :status)",
    {"id": 1, "status": "pending"},
)
print(affected)`),note:`${i} 返回值是驱动提供的影响行数，个别驱动可能返回 -1，不能把它当作失败。`},{id:"update",title:"修改",description:t?"ClickHouse 使用 ALTER TABLE mutation；等待本次 mutation 完成。":"带条件更新，避免误改整表。",code:a(`db.execute(
    ${JSON.stringify(d)},
    {"id": 1, "status": "done"},
)`),note:t?"ClickHouse mutation 会重写数据部分，可能耗时；不是普通事务，也无法回滚。mutations_sync=1 等待当前副本完成。":i},{id:"delete",title:"删除",description:t?"使用带条件的 ClickHouse 删除 mutation。":"删除前确认筛选范围；这里仅删除示例记录 3。",code:a(`db.execute(
    ${JSON.stringify(s)},
    {"id": 3},
)`),note:i},{id:"batch",title:"批量写入",description:"使用 executemany，一次提交多行绑定参数。",code:a(`rows = [
    {"id": 2, "status": "pending"},
    {"id": 3, "status": "pending"},
]
db.executemany(
    "INSERT INTO demo_db_usage (id, status) VALUES (:id, :status)",
    rows,
)`),note:t?"ClickHouse 不支持回滚。大批量数据请分批处理，具体批次大小按行宽和生产监测调整。":"大批量数据请分批处理；同一个显式 transaction() 中的多批写入会统一提交或回滚。"}];return t||o.push({id:"transaction",title:"事务",description:"整段成功才提交，任意语句抛错则自动回滚。",code:a(`with db.transaction():
    db.execute(
        "UPDATE demo_db_usage SET status = ? WHERE id = ?",
        ("processing", 1),
    )
    db.execute(
        "UPDATE demo_db_usage SET status = ? WHERE id = ?",
        ("processing", 2),
    )`),note:"MySQL 表须使用支持事务的存储引擎。不要在事务内部吞掉异常，也不要在同步事务中调用 async_* 方法。DDL 的提交行为由具体数据库决定。"}),o.push({id:"async",title:"异步读写",description:"独占线程完成每次数据库操作，等待 SQL 时不阻塞事件循环。",code:`import asyncio
from app.common.database import NewDB

async def main():
    async with NewDB(${u}) as db:
        await db.async_execute(
            "INSERT INTO demo_db_usage (id, status) VALUES (?, ?)",
            (101, "pending"),
        )
        await db.async_executemany(
            "INSERT INTO demo_db_usage (id, status) VALUES (?, ?)",
            [(102, "pending"), (103, "pending")],
        )
        rows = await db.async_query(
            "SELECT id, status FROM demo_db_usage WHERE id = ?",
            (101,),
            as_dict=True,
        )
        print(rows)

if __name__ == "__main__":
    asyncio.run(main())`,note:"每进程最多 4 个 SQL 工作线程、16 个待完成操作（含运行中），超额提交会报错。连接池限额仍生效；取消 await 不保证取消 SQL 或回滚，不能据此自动重试写入。已有事件循环中直接 await main()。"}),t||o.push({id:"async-transaction",title:"异步事务",description:"同步回调中的整段事务在同一个线程、同一连接执行。",code:`import asyncio
from app.common.database import NewDB

def update_batch(tx):
    # tx 是工作线程独占的 NewDB，回调中不能使用 await。
    tx.execute(
        "UPDATE demo_db_usage SET status = ? WHERE id = ?",
        ("done", 101),
    )
    tx.execute(
        "UPDATE demo_db_usage SET status = ? WHERE id = ?",
        ("done", 102),
    )
    return tx.query(
        "SELECT id, status FROM demo_db_usage WHERE id IN (?, ?)",
        (101, 102),
        as_dict=True,
    )

async def main():
    async with NewDB(${u}) as db:
        rows = await db.async_transaction(update_batch)
        print(rows)

if __name__ == "__main__":
    asyncio.run(main())`,note:"回调正常返回才提交，异常自动回滚。不要捕获外部 db 在回调中使用，不要返回连接或游标。运行中的回调即使 await 被取消，仍会继续执行并最终释放连接。"}),o}function g(e){return e.split(`
`).map(n=>n?`    ${n}`:"").join(`
`)}function U(){const e="仅供平台内部开发与维护。任务代码必须使用获得授权的 NewDB 业务连接，不得使用 GaussDB 访问平台库。写入示例请在隔离测试环境运行。",n=c=>`from app.bootstrap.database import GaussDB

with GaussDB() as db:
${g(c)}`;return[{id:"setup",title:"准备测试表",description:"使用独立示例表，不修改任何 wfs_* 平台系统表。",code:n(`db.execute_sql(
    "CREATE TABLE IF NOT EXISTS demo_db_usage (id INTEGER PRIMARY KEY, status VARCHAR(40))"
)`),note:e},{id:"query",title:"查询",description:"return_json=True 返回字典列表，否则返回元组列表。",code:n(`rows = db.execute_query_sql(
    "SELECT id, status FROM demo_db_usage WHERE id = ?",
    params=(1,),
    return_json=True,
)
print(rows)`),note:e},{id:"insert",title:"新增",description:"平台连接默认自动提交；execute_sql 不返回影响行数。",code:n(`db.execute_sql(
    "INSERT INTO demo_db_usage (id, status) VALUES (?, ?)",
    params=(1, "pending"),
)`),note:e},{id:"update",title:"修改",description:"通过参数绑定传递值，并明确更新条件。",code:n(`db.execute_sql(
    "UPDATE demo_db_usage SET status = ? WHERE id = ?",
    params=("done", 1),
)`),note:e},{id:"delete",title:"删除",description:"先核对记录范围，再执行带条件的删除。",code:n('db.execute_sql("DELETE FROM demo_db_usage WHERE id = ?", params=(3,))'),note:e},{id:"batch",title:"同一事务多行写入",description:"平台内部接口没有 executemany；少量多行写入可在同一事务循环处理。",code:n(`db.begin_transaction()
try:
    for row in [(2, "pending"), (3, "pending")]:
        db.execute_sql(
            "INSERT INTO demo_db_usage (id, status) VALUES (?, ?)",
            params=row,
        )
    db.set_commit()
except BaseException:
    db.set_rollback()
    raise`),note:e},{id:"transaction",title:"事务",description:"显式开始事务，成功提交，异常回滚。",code:n(`db.begin_transaction()
try:
    db.execute_sql(
        "UPDATE demo_db_usage SET status = ? WHERE id = ?",
        params=("processing", 1),
    )
    db.execute_sql(
        "UPDATE demo_db_usage SET status = ? WHERE id = ?",
        params=("processing", 2),
    )
    db.set_commit()
except BaseException:
    db.set_rollback()
    raise`),note:e},{id:"async",title:"异步调用",description:"将连接创建、整段事务和关闭都放到同一个工作线程。",code:`import asyncio
from app.bootstrap.database import GaussDB

def update_and_read():
    # 在工作线程中创建及关闭句柄，不传入外部连接。
    with GaussDB() as db:
        db.begin_transaction()
        try:
            db.execute_sql(
                "UPDATE demo_db_usage SET status = ? WHERE id = ?",
                params=("done", 1),
            )
            rows = db.execute_query_sql(
                "SELECT id, status FROM demo_db_usage WHERE id = ?",
                params=(1,),
                return_json=True,
            )
            db.set_commit()
            return rows
        except BaseException:
            db.set_rollback()
            raise

async def main():
    rows = await asyncio.to_thread(update_and_read)
    print(rows)

if __name__ == "__main__":
    asyncio.run(main())`,note:`${e} 这是同步驱动的线程卸载，并非原生异步驱动。取消 await 不会中止已开始的 SQL；批量异步调用请限制并发，避免占满平台连接池。`}]}const q={class:"surface-card database-usage-examples"},C={class:"examples-heading"},W={class:"hint"},V=["value"],P={key:0,class:"hint"},F={key:1,class:"inline-alert warning",role:"status"},M={__name:"DatabaseUsageExamples",props:{kind:{type:String,default:"business"},connectionId:String,dialect:String},setup(e){const n=e,c=b(()=>O({kind:n.kind,connectionId:n.connectionId,dialect:n.dialect})),u=f("examples.database."+n.kind,"query",d=>c.value.some(s=>s.id===d)),t=T(!1),a=T(""),i=b(()=>c.value.find(d=>d.id===u.value)||c.value[0]);R(i,()=>{t.value=!1,a.value=""});async function p(){const d=i.value;if(!d?.code)return;const s=await H(d.code);i.value===d&&(t.value=s,a.value=s?"":"请选中示例代码，再用系统的复制命令。")}return(d,s)=>(l(),E("section",q,[r("div",C,[r("h3",null,_(e.kind==="platform"?"平台数据库开发示例":"任务中的统一用法"),1),r("button",{type:"button",class:"btn",onClick:p},_(t.value?"已复制":"复制示例"),1)]),r("p",W,_(e.kind==="platform"?"仅用于平台内部开发，任务代码必须使用“任务示例与文档”中的 NewDB 示例，不能访问平台内部库。":"先在任务详情中授权连接，再通过 NewDB 使用连接标识。直接配置与 Nacos 来源使用相同写法。"),1),w(d.$slots,"settings",{},void 0,!0),r("label",null,[s[1]||(s[1]=x("示例类型",-1)),N(r("select",{class:"select","aria-label":"示例类型","onUpdate:modelValue":s[0]||(s[0]=o=>I(u)?u.value=o:null)},[(l(!0),E(L,null,B(c.value,o=>(l(),E("option",{key:o.id,value:o.id},_(o.title),9,V))),128))],512),[[D,A(u)]])]),r("p",null,_(i.value?.description),1),h(k,{class:v({"connection-example":e.kind==="business"}),code:i.value?.code||"",language:"python",label:"数据库示例代码"},null,8,["class","code"]),i.value?.note?(l(),E("p",P,_(i.value.note),1)):m("",!0),a.value?(l(),E("p",F,_(a.value),1)):m("",!0),s[2]||(s[2]=r("p",{class:"hint"},"示例仅供复制参考，页面不会执行 SQL。请按实际表结构调整，并在测试库验证。",-1))]))}},G=S(M,[["__scopeId","data-v-d5527d88"]]);export{G as D};
