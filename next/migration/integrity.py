"""Semantic reconciliation shared by read-only SQLite checks and PostgreSQL import.
Only fixed SQL statements; diagnostics report rule names/counts, never record contents.
"""
CHECKS = {
    'order_totals': 'SELECT o.id FROM orders o LEFT JOIN order_items i ON i.order_id=o.id GROUP BY o.id,o.total,o.delivery_fee HAVING o.total<>COALESCE(SUM(i.line_total),0)+o.delivery_fee OR COUNT(i.id)=0',
    'quote_totals': 'SELECT q.id FROM quotes q LEFT JOIN quote_items i ON i.quote_id=q.id GROUP BY q.id,q.total HAVING q.total<>COALESCE(SUM(i.line_total),0) OR COUNT(i.id)=0',
    'deal_lead_client': 'SELECT d.id FROM deals d JOIN leads l ON l.id=d.lead_id WHERE d.client_id<>l.client_id',
    'deal_task_client': 'SELECT dt.task_id FROM deal_tasks dt JOIN deals d ON d.id=dt.deal_id JOIN tasks t ON t.id=dt.task_id WHERE t.client_id IS NULL OR t.client_id<>d.client_id',
    'quote_order_client': 'SELECT q.id FROM quotes q JOIN deals d ON d.id=q.deal_id JOIN orders o ON o.id=q.order_id WHERE o.client_id<>d.client_id',
    'installer_dealer': 'SELECT a.id FROM partner_assignments a JOIN partner_users u ON u.id=a.installer_id WHERE a.dealer_id<>u.dealer_id OR u.role<>\'installer\'',
    'report_dealer': 'SELECT r.id FROM partner_reports r JOIN partner_assignments a ON a.id=r.assignment_id JOIN partner_users u ON u.id=r.author_id WHERE a.dealer_id<>u.dealer_id',
    'history_request': 'SELECT h.id FROM partner_history h JOIN partner_assignments a ON a.id=h.assignment_id WHERE h.request_id<>a.request_id',
    'device_object_client': 'SELECT d.id FROM service_devices d JOIN service_objects o ON o.id=d.object_id WHERE d.client_id<>o.client_id',
    'ticket_object_client': 'SELECT t.id FROM service_tickets t JOIN service_objects o ON o.id=t.object_id WHERE t.client_id<>o.client_id',
    'ticket_device_client': 'SELECT t.id FROM service_tickets t JOIN service_devices d ON d.id=t.device_id WHERE t.client_id<>d.client_id OR (t.object_id IS NOT NULL AND (d.object_id IS NULL OR t.object_id<>d.object_id))',
    'ticket_call_client': 'SELECT t.id FROM service_tickets t LEFT JOIN calls c ON c.id=t.call_id WHERE t.call_id IS NOT NULL AND (c.id IS NULL OR c.client_id IS NULL OR c.client_id<>t.client_id)',
    'visit_client': 'SELECT v.ticket_id FROM service_visits v JOIN service_tickets t ON t.id=v.ticket_id JOIN partner_requests p ON p.id=v.request_id WHERE t.client_id<>p.client_id',
    'rma_device_client': 'SELECT r.id FROM service_rma r JOIN service_tickets t ON t.id=r.ticket_id JOIN service_devices d ON d.id=r.device_id WHERE t.client_id<>d.client_id OR (t.device_id IS NOT NULL AND t.device_id<>r.device_id)',
    'rma_replacement_client': 'SELECT r.id FROM service_rma r JOIN service_devices d ON d.id=r.device_id JOIN service_devices n ON n.id=r.replacement_id WHERE d.client_id<>n.client_id OR d.id=n.id',
}

def violations(connection):
    return {name:n for name,query in CHECKS.items() if (n:=connection.execute('SELECT count(*) FROM ('+query+') AS violations').fetchone()[0])}

def postgres_assertions():
    parts=['SET LOCAL search_path TO saures_pilot, public;']
    for name,query in CHECKS.items():
        parts.append("DO $$ BEGIN IF EXISTS ("+query+") THEN RAISE EXCEPTION 'Semantic integrity: "+name+"'; END IF; END $$;")
    return parts
