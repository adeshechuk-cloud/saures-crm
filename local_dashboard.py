"""Read-only dashboard for the local demo. Amounts in integer kopecks, not revenue."""
from datetime import datetime, timezone


def snapshot(c, user):
    own = user['role'] == 'manager'
    condition = ' AND x.owner_id=?' if own else ''
    args = (user['id'],) if own else ()
    def scalar(sql, a=()): return c.execute(sql,a).fetchone()[0]
    def rows(sql, a=()): return [dict(r) for r in c.execute(sql,a)]
    today = datetime.now(timezone.utc).date().isoformat()
    stages = rows("SELECT x.stage,count(*) total,coalesce(sum(x.amount),0) amount FROM deals x WHERE x.stage NOT IN ('Успешна','Проиграна')"+condition+' GROUP BY x.stage',args)
    tasks = rows("SELECT x.id,x.title,x.due,x.status,coalesce(c.name,'') client FROM tasks x LEFT JOIN clients c ON c.id=x.client_id WHERE x.status IN ('Открыта','В работе')"+condition+" ORDER BY CASE WHEN x.due='' THEN 1 ELSE 0 END,x.due,x.id LIMIT 6",args)
    tickets = [] if user['role']=='viewer' else rows("SELECT x.id,x.title,x.priority,x.status,c.name client FROM service_tickets x JOIN clients c ON c.id=x.client_id WHERE 1=1"+condition+' ORDER BY x.id DESC LIMIT 5',args)
    calls = [] if user['role']=='viewer' else rows("SELECT x.id,x.direction,x.outcome,x.occurred,coalesce(c.name,'Клиент не сопоставлен') client FROM calls x LEFT JOIN clients c ON c.id=x.client_id WHERE 1=1"+condition+' ORDER BY x.occurred DESC,x.id DESC LIMIT 5',args)
    orders = rows("SELECT x.id,x.shipping,x.status,x.total,c.name client FROM orders x JOIN clients c ON c.id=x.client_id WHERE x.status!='Отменён'"+condition+' ORDER BY x.id DESC LIMIT 5',args)
    return {'scope':'own' if own else 'shared','today':today,
        'leads':scalar("SELECT count(*) FROM leads x WHERE x.status='Новый'"+condition,args),
        'deals':sum(x['total'] for x in stages),'deal_amount':sum(x['amount'] for x in stages),'stages':stages,
        'orders':scalar("SELECT count(*) FROM orders x WHERE x.status!='Отменён'"+condition,args),
        'order_amount':scalar("SELECT coalesce(sum(x.total),0) FROM orders x WHERE x.status!='Отменён'"+condition,args),
        'open_tasks':scalar("SELECT count(*) FROM tasks x WHERE x.status IN ('Открыта','В работе')"+condition,args),
        'overdue':scalar("SELECT count(*) FROM tasks x WHERE x.status IN ('Открыта','В работе') AND x.due!='' AND x.due<?"+condition,(today,*args)),
        'tasks':tasks,'tickets':tickets,'calls':calls,'recent_orders':orders,'cloud':'not_connected'}
