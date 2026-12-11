from django.db import migrations


def tao_ton_kho(apps, schema_editor):
    Sach = apps.get_model("books", "Sach")
    TonKho = apps.get_model("inventory", "TonKho")
    co_san = set(TonKho.objects.values_list("sach_id", flat=True))
    TonKho.objects.bulk_create(
        [TonKho(sach_id=ma, so_luong_ton=0) for ma in Sach.objects.values_list("ma_sach", flat=True) if ma not in co_san]
    )


class Migration(migrations.Migration):
    dependencies = [
        ("inventory", "0001_initial"),
    ]

    operations = [
        migrations.RunPython(tao_ton_kho, migrations.RunPython.noop),
    ]
