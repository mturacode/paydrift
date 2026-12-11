-- Synthetic app data for the PayDrift demo. Nothing here is real.
-- Runs once, as the database owner, when the demo database is created.

CREATE TABLE public.subscriptions (
    id                     bigserial PRIMARY KEY,
    stripe_subscription_id text NOT NULL UNIQUE,
    stripe_customer_id     text,
    status                 text NOT NULL,
    plan                   text,
    customer_email         text            -- PayDrift never selects this column
);

INSERT INTO public.subscriptions
    (stripe_subscription_id, stripe_customer_id, status, plan, customer_email)
VALUES
    ('sub_match',                'cus_match',      'active',   'pro',   'match@example.invalid'),
    ('sub_canceled_but_billing', 'cus_state',      'canceled', 'pro',   'state@example.invalid'),
    ('sub_refunded_but_active',  'cus_refund',     'active',   'basic', 'refund@example.invalid'),
    ('sub_unpaid_but_active',    'cus_unpaid',     'active',   'pro',   'unpaid@example.invalid'),
    ('sub_plan_mismatch',        'cus_plan',       'active',   'pro',   'plan@example.invalid'),
    ('sub_customer_drift',       'cus_local',      'trialing', 'pro',   'drift@example.invalid'),
    ('sub_missing_in_provider',  'cus_local_only', 'active',   'basic', 'local@example.invalid');

-- The role PayDrift connects as: it can read the table and nothing else.
-- PayDrift refuses to run if this role could write to the schema.
CREATE ROLE paydrift_reader LOGIN PASSWORD 'paydrift-demo-only';
GRANT CONNECT ON DATABASE paydrift_demo TO paydrift_reader;
GRANT USAGE ON SCHEMA public TO paydrift_reader;
GRANT SELECT ON public.subscriptions TO paydrift_reader;
