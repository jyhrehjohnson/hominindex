from django.db import migrations, models


class Migration(migrations.Migration):

    dependencies = [
        ("hominindex", "0044_region_choices_post"),
    ]

    operations = [
        migrations.AddField(
            model_name="publication",
            name="analysis_method",
            field=models.CharField(
                blank=True,
                choices=[
                    ("PARS", "Parsimony"),
                    ("BAYES", "Bayesian"),
                    ("BOTH", "Parsimony and Bayesian"),
                    ("OTHER", "Other analysis (e.g. distance, likelihood, morphometric)"),
                    ("NONE", "No phylogenetic analysis (description, diagnosis, scoring standard)"),
                ],
                help_text="How this source analyzed its characters. Leave blank if not yet checked.",
                max_length=10,
                null=True,
            ),
        ),
    ]
