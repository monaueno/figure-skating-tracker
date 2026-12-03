-- Coach labels per feature, so detection accuracy can be measured feature by
-- feature instead of only on the final level.
--
-- level_features is the 2026-27 ISU catalog of spin level features. Level =
-- number of valid features (max 4), and Level 4 needs at least one feature with
-- qualifies_for_level_4. Day 7 will tie features to rule_versions.

begin;

alter table coach_labels
    add column true_revolutions real check (true_revolutions >= 0);

create table level_features (
    code                  text primary key,
    name                  text not null,
    display_order         int  not null unique,
    -- How many of this feature can count in one spin (difficult variations: 2).
    max_per_spin          int  not null default 1 check (max_per_spin between 1 and 4),
    qualifies_for_level_4 boolean not null default false
);

create table coach_label_features (
    spin_id      bigint not null references coach_labels (spin_id) on delete cascade,
    feature_code text   not null references level_features (code),
    count        int    not null default 1 check (count >= 1),
    primary key (spin_id, feature_code)
);

insert into level_features (code, name, display_order, max_per_spin, qualifies_for_level_4) values
    ('difficult_variation',          'Difficult spin variation',            1, 2, false),
    ('difficult_entrance',           'Difficult entrance',                  2, 1, false),
    ('difficult_exit',               'Difficult exit',                      3, 1, true),
    ('change_foot_jump',             'Change of foot executed by a jump',   4, 1, false),
    ('jump_same_foot',               'Jump within the spin (same foot)',    5, 1, false),
    ('difficult_change_of_position', 'Difficult change of position',        6, 1, false),
    ('change_of_edge',               'Clear change of edge',                7, 1, true),
    ('both_directions',              'Both directions',                     8, 1, true),
    ('increase_of_speed',            'Clear increase of speed',             9, 1, true),
    ('eight_revolutions',            'At least 8 revolutions (camel, layback or difficult variation)', 10, 1, false),
    ('difficult_flying_entry',       'Difficult flying entry variation',   11, 1, true),
    ('difficult_blade_feature',      'Difficult blade feature',            12, 1, false),
    ('windmills',                    'Windmills',                          13, 1, true),
    ('layback_position_change',      'Layback position change',            14, 1, false),
    ('biellmann_after_layback',      'Biellmann after layback',            15, 1, false);

alter table level_features       enable row level security;
alter table coach_label_features enable row level security;

commit;
