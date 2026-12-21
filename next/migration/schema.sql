-- PostgreSQL isolated demo pilot. Deliberately fails if schema already exists.
CREATE SCHEMA saures_pilot;
CREATE TABLE saures_pilot.meta (key text PRIMARY KEY, value text NOT NULL CHECK (value='demo'));
CREATE TABLE saures_pilot.users (id bigint PRIMARY KEY, name text NOT NULL, role text NOT NULL, active bigint NOT NULL CHECK(active IN (0,1)));
CREATE TABLE saures_pilot.clients (id bigint PRIMARY KEY, name text NOT NULL, kind text NOT NULL, city text NOT NULL, status text NOT NULL, owner_id bigint REFERENCES saures_pilot.users(id), merged_into bigint REFERENCES saures_pilot.clients(id) DEFERRABLE INITIALLY DEFERRED);
CREATE TABLE saures_pilot.products (id bigint PRIMARY KEY, sku text UNIQUE NOT NULL, name text NOT NULL, category text NOT NULL, retail bigint NOT NULL CHECK(retail>=0), dealer bigint NOT NULL CHECK(dealer>=0), stock bigint NOT NULL CHECK(stock>=0), active bigint NOT NULL CHECK(active IN (0,1)), description text NOT NULL DEFAULT '', created text NOT NULL DEFAULT '', updated text NOT NULL DEFAULT '');
CREATE TABLE saures_pilot.orders (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), source text NOT NULL, external_id text, status text NOT NULL, payment text NOT NULL, shipping text NOT NULL, delivery_fee bigint NOT NULL CHECK(delivery_fee>=0), total bigint NOT NULL CHECK(total>=0), created text NOT NULL, address text NOT NULL DEFAULT '', delivery_method text NOT NULL DEFAULT '', notes text NOT NULL DEFAULT '', updated text NOT NULL DEFAULT '', UNIQUE(source,external_id));
CREATE TABLE saures_pilot.order_items (id bigint PRIMARY KEY, order_id bigint NOT NULL REFERENCES saures_pilot.orders(id), product_id bigint NOT NULL REFERENCES saures_pilot.products(id), sku text NOT NULL, name text NOT NULL, quantity bigint NOT NULL CHECK(quantity>0), unit_price bigint NOT NULL CHECK(unit_price>=0), discount_bp bigint NOT NULL CHECK(discount_bp BETWEEN 0 AND 10000), line_total bigint NOT NULL CHECK(line_total>=0));
CREATE INDEX ON saures_pilot.orders(client_id);
CREATE INDEX ON saures_pilot.order_items(order_id);
CREATE TABLE saures_pilot.tasks (id bigint PRIMARY KEY, title text NOT NULL, client_id bigint REFERENCES saures_pilot.clients(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), due text NOT NULL, status text NOT NULL, created text NOT NULL, updated text NOT NULL, notes text NOT NULL DEFAULT '');
CREATE INDEX ON saures_pilot.tasks(client_id);
CREATE TABLE saures_pilot.leads (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), title text NOT NULL, pipeline text NOT NULL, source text NOT NULL, need text NOT NULL, status text NOT NULL, reason text NOT NULL, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.deals (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), lead_id bigint UNIQUE REFERENCES saures_pilot.leads(id), title text NOT NULL, pipeline text NOT NULL, stage text NOT NULL, need text NOT NULL, amount bigint NOT NULL CHECK(amount>=0), probability bigint NOT NULL CHECK(probability BETWEEN 0 AND 100), next_action text NOT NULL, next_due text NOT NULL, reason text NOT NULL, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.deal_tasks (deal_id bigint NOT NULL REFERENCES saures_pilot.deals(id), task_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.tasks(id), PRIMARY KEY(deal_id,task_id));
CREATE TABLE saures_pilot.quotes (id bigint PRIMARY KEY, deal_id bigint NOT NULL REFERENCES saures_pilot.deals(id), version bigint NOT NULL CHECK(version>0), client_snapshot text NOT NULL, title text NOT NULL, tier text NOT NULL CHECK(tier IN ('retail','dealer')), total bigint NOT NULL CHECK(total>=0), valid_until text NOT NULL, terms text NOT NULL, status text NOT NULL, order_id bigint UNIQUE REFERENCES saures_pilot.orders(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), created text NOT NULL, updated text NOT NULL, UNIQUE(deal_id,version));
CREATE TABLE saures_pilot.quote_items (id bigint PRIMARY KEY, quote_id bigint NOT NULL REFERENCES saures_pilot.quotes(id), product_id bigint NOT NULL REFERENCES saures_pilot.products(id), sku text NOT NULL, name text NOT NULL, quantity bigint NOT NULL CHECK(quantity>0), unit_price bigint NOT NULL CHECK(unit_price>=0), discount_bp bigint NOT NULL CHECK(discount_bp BETWEEN 0 AND 10000), line_total bigint NOT NULL CHECK(line_total>=0));
CREATE TABLE saures_pilot.sales_drafts (id bigint PRIMARY KEY, deal_id bigint NOT NULL REFERENCES saures_pilot.deals(id), channel text NOT NULL CHECK(channel IN ('email','messenger')), subject text NOT NULL, body text NOT NULL, owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), created text NOT NULL, updated text NOT NULL);
CREATE INDEX ON saures_pilot.leads(client_id);
CREATE INDEX ON saures_pilot.deals(client_id);
CREATE INDEX ON saures_pilot.quote_items(quote_id);
CREATE INDEX ON saures_pilot.sales_drafts(deal_id);
CREATE TABLE saures_pilot.dealers (id bigint PRIMARY KEY, client_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.clients(id), work text NOT NULL, discount text NOT NULL, on_site bigint NOT NULL CHECK(on_site IN (0,1)), status text NOT NULL, notes text NOT NULL, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.partner_users (id bigint PRIMARY KEY, dealer_id bigint NOT NULL REFERENCES saures_pilot.dealers(id), name text NOT NULL, role text NOT NULL CHECK(role IN ('owner','installer')), active bigint NOT NULL CHECK(active IN (0,1)));
CREATE TABLE saures_pilot.partner_requests (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), title text NOT NULL, kind text NOT NULL, address text NOT NULL, need text NOT NULL, status text NOT NULL, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.partner_assignments (id bigint PRIMARY KEY, request_id bigint NOT NULL REFERENCES saures_pilot.partner_requests(id), dealer_id bigint NOT NULL REFERENCES saures_pilot.dealers(id), installer_id bigint REFERENCES saures_pilot.partner_users(id), status text NOT NULL, active bigint NOT NULL CHECK(active IN (0,1)), assigned text NOT NULL, accept_due text NOT NULL, contact_due text NOT NULL, accepted text NOT NULL, contacted text NOT NULL, visit text NOT NULL, reason text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.partner_history (id bigint PRIMARY KEY, request_id bigint NOT NULL REFERENCES saures_pilot.partner_requests(id), assignment_id bigint REFERENCES saures_pilot.partner_assignments(id), actor text NOT NULL, status text NOT NULL, note text NOT NULL, created text NOT NULL);
CREATE TABLE saures_pilot.partner_reports (id bigint PRIMARY KEY, assignment_id bigint NOT NULL REFERENCES saures_pilot.partner_assignments(id), version bigint NOT NULL CHECK(version>0), author_id bigint NOT NULL REFERENCES saures_pilot.partner_users(id), work text NOT NULL, serials text NOT NULL, equipment_cost bigint NOT NULL CHECK(equipment_cost>=0), labor_cost bigint NOT NULL CHECK(labor_cost>=0), result text NOT NULL, created text NOT NULL, UNIQUE(assignment_id,version));
CREATE UNIQUE INDEX partner_one_active ON saures_pilot.partner_assignments(request_id) WHERE active=1;
CREATE INDEX ON saures_pilot.partner_assignments(dealer_id,active);
CREATE INDEX ON saures_pilot.partner_reports(assignment_id);

CREATE TABLE saures_pilot.service_objects (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), name text NOT NULL, address text NOT NULL, kind text NOT NULL, notes text NOT NULL, created text NOT NULL, updated text NOT NULL);

CREATE TABLE saures_pilot.service_devices (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), object_id bigint REFERENCES saures_pilot.service_objects(id), product_id bigint REFERENCES saures_pilot.products(id), serial text NOT NULL UNIQUE, model text NOT NULL, revision text NOT NULL, firmware text NOT NULL, batch text NOT NULL, installed text NOT NULL, notes text NOT NULL, created text NOT NULL, updated text NOT NULL);

CREATE TABLE saures_pilot.service_tickets (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), object_id bigint REFERENCES saures_pilot.service_objects(id), device_id bigint REFERENCES saures_pilot.service_devices(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), call_id bigint UNIQUE, title text NOT NULL, description text NOT NULL, category text NOT NULL, priority text NOT NULL, status text NOT NULL, first_due text NOT NULL, first_response text NOT NULL DEFAULT '', resolution text NOT NULL DEFAULT '', created text NOT NULL, updated text NOT NULL);

CREATE TABLE saures_pilot.service_history (id bigint PRIMARY KEY, ticket_id bigint NOT NULL REFERENCES saures_pilot.service_tickets(id), actor_id bigint NOT NULL REFERENCES saures_pilot.users(id), action text NOT NULL, note text NOT NULL, created text NOT NULL);

CREATE TABLE saures_pilot.service_visits (ticket_id bigint PRIMARY KEY REFERENCES saures_pilot.service_tickets(id), request_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.partner_requests(id));

CREATE TABLE saures_pilot.service_rma (id bigint PRIMARY KEY, ticket_id bigint NOT NULL REFERENCES saures_pilot.service_tickets(id), device_id bigint NOT NULL REFERENCES saures_pilot.service_devices(id), owner_id bigint NOT NULL REFERENCES saures_pilot.users(id), status text NOT NULL, warranty text NOT NULL, diagnosis text NOT NULL DEFAULT '', decision text NOT NULL DEFAULT '', replacement_id bigint REFERENCES saures_pilot.service_devices(id), created text NOT NULL, updated text NOT NULL);

CREATE TABLE saures_pilot.service_rma_history (id bigint PRIMARY KEY, rma_id bigint NOT NULL REFERENCES saures_pilot.service_rma(id), actor_id bigint NOT NULL REFERENCES saures_pilot.users(id), status text NOT NULL, note text NOT NULL, created text NOT NULL);

CREATE TABLE saures_pilot.service_knowledge (id bigint PRIMARY KEY, title text NOT NULL, category text NOT NULL, body text NOT NULL, author_id bigint NOT NULL REFERENCES saures_pilot.users(id), published bigint NOT NULL DEFAULT 0, created text NOT NULL, updated text NOT NULL);
CREATE UNIQUE INDEX service_serial_case ON saures_pilot.service_devices(upper(serial));
CREATE UNIQUE INDEX service_one_active_rma ON saures_pilot.service_rma(device_id) WHERE status!='Закрыта';
CREATE INDEX ON saures_pilot.service_tickets(client_id);
CREATE INDEX ON saures_pilot.service_devices(client_id);

ALTER TABLE saures_pilot.service_knowledge ADD CHECK (published IN (0,1));
ALTER TABLE saures_pilot.service_tickets ADD CHECK (priority IN ('P1','P2','P3','P4'));
ALTER TABLE saures_pilot.service_rma ADD CHECK (replacement_id IS NULL OR replacement_id <> device_id);

CREATE TABLE saures_pilot.calls (id bigint PRIMARY KEY,provider text NOT NULL,external_id text NOT NULL,direction text NOT NULL CHECK(direction IN ('incoming','outgoing')),outcome text NOT NULL CHECK(outcome IN ('answered','missed')),occurred text NOT NULL,duration bigint NOT NULL CHECK(duration>=0),owner_id bigint NOT NULL REFERENCES saures_pilot.users(id),client_id bigint REFERENCES saures_pilot.clients(id),transcript text NOT NULL,transcript_source text NOT NULL,status text NOT NULL,revision bigint NOT NULL CHECK(revision>=0),created text NOT NULL,updated text NOT NULL, UNIQUE(provider,external_id));
CREATE INDEX ON saures_pilot.calls(owner_id,occurred);
CREATE INDEX ON saures_pilot.calls(client_id);
CREATE TABLE saures_pilot.call_drafts (id bigint PRIMARY KEY,call_id bigint NOT NULL REFERENCES saures_pilot.calls(id),channel text NOT NULL CHECK(channel IN ('email','messenger')),subject text NOT NULL,body text NOT NULL,created text NOT NULL,updated text NOT NULL,UNIQUE(call_id,channel));
CREATE TABLE saures_pilot.analytics_plans (month text PRIMARY KEY,target bigint NOT NULL CHECK(target>=0),actor_id bigint NOT NULL REFERENCES saures_pilot.users(id),updated text NOT NULL);
ALTER TABLE saures_pilot.service_tickets ADD CONSTRAINT service_ticket_call_fk FOREIGN KEY(call_id) REFERENCES saures_pilot.calls(id) DEFERRABLE INITIALLY DEFERRED;

CREATE TABLE saures_pilot.audit (id bigint PRIMARY KEY, user_id bigint REFERENCES saures_pilot.users(id), action text NOT NULL, entity text NOT NULL, entity_id bigint, detail text NOT NULL, created text NOT NULL);
CREATE TABLE saures_pilot.order_history (id bigint PRIMARY KEY, order_id bigint NOT NULL REFERENCES saures_pilot.orders(id), actor_id bigint NOT NULL REFERENCES saures_pilot.users(id), action text NOT NULL, detail text NOT NULL, created text NOT NULL);
CREATE TABLE saures_pilot.interactions (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), kind text NOT NULL, subject text NOT NULL, notes text NOT NULL, occurred text NOT NULL, author_id bigint NOT NULL REFERENCES saures_pilot.users(id), created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.client_merges (id bigint PRIMARY KEY, source_id bigint NOT NULL REFERENCES saures_pilot.clients(id), target_id bigint NOT NULL REFERENCES saures_pilot.clients(id), snapshot text NOT NULL, actor_id bigint NOT NULL REFERENCES saures_pilot.users(id), created text NOT NULL);
CREATE INDEX ON saures_pilot.order_history (order_id, id DESC);
CREATE INDEX ON saures_pilot.interactions (client_id, occurred DESC, id DESC);
CREATE INDEX ON saures_pilot.client_merges (target_id, id DESC);

CREATE TABLE saures_pilot.local_projects(id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), title text NOT NULL, direction text NOT NULL CHECK(direction IN ('B2B','ЖКХ','Проекты')), stage text NOT NULL CHECK(stage IN ('Подготовка','Проектирование','Согласование','Реализация','Завершён','Отменён')), sites bigint NOT NULL CHECK(sites>=0), target_date text NOT NULL, notes text NOT NULL, revision bigint NOT NULL DEFAULT 1, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.local_project_deals(project_id bigint NOT NULL REFERENCES saures_pilot.local_projects(id),deal_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.deals(id),PRIMARY KEY(project_id,deal_id));
CREATE TABLE saures_pilot.local_training_events(id bigint PRIMARY KEY,title text NOT NULL,event_date text NOT NULL,place text NOT NULL,capacity bigint NOT NULL CHECK(capacity BETWEEN 1 AND 1000),status text NOT NULL,revision bigint NOT NULL DEFAULT 1,created text NOT NULL,updated text NOT NULL);
CREATE TABLE saures_pilot.local_training_people(id bigint PRIMARY KEY,event_id bigint NOT NULL REFERENCES saures_pilot.local_training_events(id),dealer_id bigint NOT NULL REFERENCES saures_pilot.dealers(id),name text NOT NULL,name_key text NOT NULL,position text NOT NULL,status text NOT NULL,completion bigint NOT NULL DEFAULT 0 CHECK(completion IN (0,1)),revision bigint NOT NULL DEFAULT 1,created text NOT NULL,updated text NOT NULL,UNIQUE(event_id,dealer_id,name_key));
CREATE TABLE saures_pilot.local_price_columns(
      product_id bigint PRIMARY KEY REFERENCES saures_pilot.products(id),
      col1 bigint CHECK(col1>=0), col2 bigint CHECK(col2>=0), col3 bigint CHECK(col3>=0),
      revision bigint NOT NULL CHECK(revision>0));
CREATE TABLE saures_pilot.local_dealer_terms(
      client_id bigint PRIMARY KEY REFERENCES saures_pilot.clients(id),
      column_no bigint NOT NULL CHECK(column_no BETWEEN 0 AND 3),
      revision bigint NOT NULL CHECK(revision>0));
CREATE TABLE saures_pilot.local_dealer_prices(
      client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), product_id bigint NOT NULL REFERENCES saures_pilot.products(id),
      price bigint CHECK(price>=0), revision bigint NOT NULL CHECK(revision>0),
      PRIMARY KEY(client_id,product_id));
CREATE INDEX ON saures_pilot.local_projects (client_id);

CREATE TABLE saures_pilot.partner_photos (id bigint PRIMARY KEY,report_id bigint NOT NULL REFERENCES saures_pilot.partner_reports(id),mime text NOT NULL CHECK(mime IN ('image/jpeg','image/png')),content bytea NOT NULL CHECK(octet_length(content) BETWEEN 1 AND 1048576));
CREATE TABLE saures_pilot.call_audio (
 call_id bigint PRIMARY KEY REFERENCES saures_pilot.calls(id),
 mime text NOT NULL CHECK(mime IN ('audio/wav','audio/mpeg','audio/ogg','audio/flac','audio/mp4')),
 sha256 text NOT NULL,
 content bytea NOT NULL CHECK(octet_length(content) BETWEEN 1 AND 15728640),
 CHECK(sha256=encode(pg_catalog.sha256(content),'hex'))
);

-- Local durable recognition preparation; no provider dispatch state in this revision.
CREATE TABLE saures_pilot.pilot_speechkit_jobs (
 call_id bigint PRIMARY KEY REFERENCES saures_pilot.calls(id),
 audio_sha256 text NOT NULL CHECK(audio_sha256 ~ '^[0-9a-f]{64}$'),
 audio_mime text NOT NULL CHECK(audio_mime IN ('audio/wav','audio/mpeg')),
 audio_bytes bigint NOT NULL CHECK(audio_bytes BETWEEN 1 AND 15728640),
 call_duration bigint NOT NULL CHECK(call_duration BETWEEN 1 AND 1800),
 call_revision bigint NOT NULL CHECK(call_revision>=0),
 owner_id bigint NOT NULL REFERENCES saures_pilot.users(id),
 client_id bigint REFERENCES saures_pilot.clients(id),
 requested_by bigint NOT NULL REFERENCES saures_pilot.users(id),
 requested_at timestamptz NOT NULL DEFAULT now(),
 status text NOT NULL CHECK(status='awaiting_provider')
);

CREATE TABLE saures_pilot.exchange_events(id bigint PRIMARY KEY,event_key text NOT NULL UNIQUE,body_hash text NOT NULL,payload text NOT NULL,status text NOT NULL,error text NOT NULL DEFAULT '',order_id bigint REFERENCES saures_pilot.orders(id),attempts bigint NOT NULL DEFAULT 0,created text NOT NULL,updated text NOT NULL);
CREATE TABLE saures_pilot.unf_links(kind text NOT NULL CHECK(kind IN ('client','product','order')),local_id bigint NOT NULL,external_id text NOT NULL,revision bigint NOT NULL DEFAULT 0,PRIMARY KEY(kind,local_id),UNIQUE(kind,external_id));
CREATE TABLE saures_pilot.unf_commands(id bigint PRIMARY KEY,order_id bigint NOT NULL REFERENCES saures_pilot.orders(id),kind text NOT NULL CHECK(kind IN ('export_order','invoice')),payload text NOT NULL,status text NOT NULL DEFAULT 'pending',result text NOT NULL DEFAULT '',error text NOT NULL DEFAULT '',attempts bigint NOT NULL DEFAULT 0,created text NOT NULL,updated text NOT NULL,UNIQUE(order_id,kind));
CREATE TABLE saures_pilot.unf_events(id bigint PRIMARY KEY,event_key text NOT NULL UNIQUE,digest text NOT NULL,status text NOT NULL,error text NOT NULL DEFAULT '',created text NOT NULL,updated text NOT NULL);
CREATE TABLE saures_pilot.unf_finance(order_id bigint PRIMARY KEY REFERENCES saures_pilot.orders(id),invoice_number text NOT NULL DEFAULT '',paid bigint NOT NULL DEFAULT 0,realized bigint NOT NULL DEFAULT 0,updated text NOT NULL);
CREATE TABLE saures_pilot.unf_demo_seq(id bigint PRIMARY KEY,kind text NOT NULL);
CREATE TABLE saures_pilot.local_notification_reads(user_id bigint NOT NULL REFERENCES saures_pilot.users(id), kind text NOT NULL CHECK(kind IN ('task','deal','ticket')),
        source_id bigint NOT NULL, revision text NOT NULL, read_at text NOT NULL,
        PRIMARY KEY(user_id,kind,source_id));
CREATE TABLE saures_pilot.local_quote_revisions(source_id bigint PRIMARY KEY REFERENCES saures_pilot.quotes(id),
      new_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.quotes(id),
      request_hash text NOT NULL, created text NOT NULL);

CREATE TABLE saures_pilot.client_accounts (id bigint PRIMARY KEY, client_id bigint NOT NULL REFERENCES saures_pilot.clients(id), active bigint NOT NULL CHECK(active IN (0,1)));
CREATE TABLE saures_pilot.customer_ticket_receipts (account_id bigint NOT NULL REFERENCES saures_pilot.client_accounts(id), request_key text NOT NULL, payload_hash text NOT NULL, ticket_id bigint NOT NULL UNIQUE REFERENCES saures_pilot.service_tickets(id), created text NOT NULL, PRIMARY KEY(account_id,request_key));

CREATE TABLE saures_pilot.legacy_client_details (id bigint PRIMARY KEY REFERENCES saures_pilot.clients(id), country text NOT NULL, region text NOT NULL, address text NOT NULL, phone text NOT NULL, email text NOT NULL, inn text NOT NULL, kpp text NOT NULL, messenger text NOT NULL, website text NOT NULL, source text NOT NULL, notes text NOT NULL, created text NOT NULL, updated text NOT NULL);
CREATE TABLE saures_pilot.legacy_dealer_details (id bigint PRIMARY KEY REFERENCES saures_pilot.dealers(id), messenger text NOT NULL, website text NOT NULL);
CREATE TABLE saures_pilot.legacy_call_details (id bigint PRIMARY KEY REFERENCES saures_pilot.calls(id), phone text NOT NULL, phone_key text NOT NULL, proposal text NOT NULL, result text NOT NULL);
