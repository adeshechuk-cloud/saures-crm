"""Bench lifecycle hooks. No data downloads, background jobs or seeding."""
from saures_crm.catalog_import.install import ensure_schema
from saures_crm.counterparty.install import ensure_links


def after_install():
    ensure_schema(); ensure_links()
    from saures_crm.tasks import ensure_schema as ensure_tasks
    ensure_tasks()
    from saures_crm.mail import ensure_schema as ensure_mail
    ensure_mail()
    from saures_crm.telephony import ensure_schema as ensure_telephony
    ensure_telephony()
    from saures_crm.ui_setup import configure_ui, configure_sales_layouts, configure_stage2, configure_brand
    configure_ui()
    configure_stage2()
    configure_brand()
    configure_sales_layouts()
    from saures_crm.pipelines import migrate
    migrate()


def after_migrate():
    ensure_schema(); ensure_links()
    from saures_crm.tasks import ensure_schema as ensure_tasks
    ensure_tasks()
    from saures_crm.mail import ensure_schema as ensure_mail
    ensure_mail()
    from saures_crm.telephony import ensure_schema as ensure_telephony
    ensure_telephony()

    from saures_crm.ui_setup import configure_sales_layouts, configure_brand
    configure_brand()
    configure_sales_layouts()
    from saures_crm.pipelines import migrate
    migrate()
