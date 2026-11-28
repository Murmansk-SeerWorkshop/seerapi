import sqlite3

from solaris.analyze.output.pet_soulmark_display_facts import (
    replace_pet_soulmark_display_facts,
)


def test_partner_upgrade_does_not_require_special_effect_facts():
    with sqlite3.connect(':memory:') as connection:
        connection.executescript(
            """
            CREATE TABLE soulmark (
                id INTEGER PRIMARY KEY, intensified INTEGER NOT NULL,
                is_adv INTEGER NOT NULL, intensified_to_id INTEGER,
                desc TEXT NOT NULL, analyze_desc TEXT,
                desc_formatting_adjustment TEXT
            );
            CREATE TABLE petsoulmarklink (pet_id INTEGER, soulmark_id INTEGER);
            CREATE TABLE pet_partner_upgrade (
                pet_id INTEGER PRIMARY KEY,
                before_description TEXT NOT NULL, after_description TEXT NOT NULL
            );
            INSERT INTO soulmark VALUES
                (10, 0, 0, NULL, 'base', NULL, NULL),
                (20, 0, 0, NULL, 'upgrade', NULL, NULL);
            INSERT INTO petsoulmarklink VALUES (7000, 10), (7000, 20);
            INSERT INTO pet_partner_upgrade VALUES (7000, 'base', 'upgrade');
            """
        )

        replace_pet_soulmark_display_facts(connection, now=1.0)

        assert connection.execute(
            'SELECT soulmark_id, display_kind FROM pet_soulmark_display '
            'WHERE pet_id = 7000 ORDER BY display_order'
        ).fetchall() == [(10, 'base'), (20, 'partner_upgrade')]
