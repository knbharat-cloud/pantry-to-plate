"""Offline unit tests for preference, pantry, recipe and grocery tools."""

from pantry_to_plate.tools import (
    build_grocery_list,
    check_pantry,
    estimate_cost,
    get_preferences,
    get_recipe,
    save_meal_plan,
    save_preferences,
    search_recipes,
    update_pantry,
)
from pantry_to_plate.tools.common import PANTRY_KEY, PAST_MEALS_KEY, PREFS_KEY, prices


def _ids(result: dict) -> set[str]:
    return {r["id"] for r in result["recipes"]}


# --- Preferences ------------------------------------------------------------------------------


def test_get_preferences_defaults(ctx):
    res = get_preferences(ctx)
    assert res["status"] == "success"
    assert res["preferences"]["household_size"] == 2
    assert res["preferences"]["allergies"] == []
    assert res["recent_meals"] == []


def test_save_preferences_persists_under_user_key(ctx):
    res = save_preferences(
        ctx,
        allergies=["Peanut", " peanut ", "Shellfish"],
        disliked_ingredients=["Mushrooms"],
        household_size=3,
        weekly_budget_usd=59.999,
    )
    assert res["status"] == "success"
    stored = ctx.state[PREFS_KEY]
    assert stored["allergies"] == ["peanut", "shellfish"]  # normalised, de-duplicated, sorted
    assert stored["disliked_ingredients"] == ["mushrooms"]
    assert stored["household_size"] == 3
    assert stored["weekly_budget_usd"] == 60.0
    assert get_preferences(ctx)["preferences"] == stored


def test_save_preferences_partial_update_keeps_other_fields(ctx):
    save_preferences(ctx, allergies=["dairy"], household_size=4)
    save_preferences(ctx, weekly_budget_usd=100)
    prefs = ctx.state[PREFS_KEY]
    assert prefs["allergies"] == ["dairy"]
    assert prefs["household_size"] == 4
    assert prefs["weekly_budget_usd"] == 100.0


def test_save_preferences_diet_normalisation(ctx):
    assert save_preferences(ctx, diet="Gluten-Free")["preferences"]["diet"] == "gluten_free"
    assert save_preferences(ctx, diet="gluten_free")["preferences"]["diet"] == "gluten_free"
    assert save_preferences(ctx, diet="VEGAN")["preferences"]["diet"] == "vegan"
    assert save_preferences(ctx, diet="none")["preferences"]["diet"] is None


def test_save_preferences_rejects_unknown_diet(ctx):
    res = save_preferences(ctx, diet="carnivore")
    assert res["status"] == "error"
    assert "carnivore" in res["error_message"]
    assert PREFS_KEY not in ctx.state


def test_save_preferences_validation_errors(ctx):
    for kwargs in (
        {"household_size": 0},
        {"household_size": 13},
        {"weekly_budget_usd": 0},
        {"weekly_budget_usd": -5},
    ):
        res = save_preferences(ctx, **kwargs)
        assert res["status"] == "error", kwargs
    assert PREFS_KEY not in ctx.state


def test_save_preferences_non_positive_limits_clear_field(ctx):
    save_preferences(ctx, max_prep_minutes=30, calorie_target_per_meal=500)
    prefs = save_preferences(ctx, max_prep_minutes=0, calorie_target_per_meal=-1)["preferences"]
    assert prefs["max_prep_minutes"] is None
    assert prefs["calorie_target_per_meal"] is None


# --- Pantry -----------------------------------------------------------------------------------


def test_check_pantry_seeds_default_into_state(ctx):
    res = check_pantry(ctx)
    assert res["status"] == "success"
    assert res["items"]["rice"] == {"qty": 1000, "unit": "g"}
    assert PANTRY_KEY in ctx.state


def test_check_pantry_returns_copy(ctx):
    check_pantry(ctx)["items"]["rice"]["qty"] = 1
    assert check_pantry(ctx)["items"]["rice"]["qty"] == 1000


def test_update_pantry_add_remove_set(ctx):
    res = update_pantry("Rice", 500, ctx)
    assert res == {"status": "success", "item": "rice", "qty": 1500, "unit": "g"}
    assert update_pantry("rice", 200, ctx, mode="remove")["qty"] == 1300
    assert update_pantry("rice", 50, ctx, mode="set")["qty"] == 50
    assert ctx.state[PANTRY_KEY]["rice"] == {"qty": 50, "unit": "g"}


def test_update_pantry_new_item_uses_catalog_unit(ctx):
    res = update_pantry("tofu", 400, ctx)
    assert res["status"] == "success"
    assert res["unit"] == prices()["tofu"]["unit"]
    assert check_pantry(ctx)["items"]["tofu"]["qty"] == 400


def test_update_pantry_removing_everything_drops_item(ctx):
    res = update_pantry("eggs", 100, ctx, mode="remove")
    assert res["qty"] == 0
    assert "eggs" not in check_pantry(ctx)["items"]


def test_update_pantry_unknown_item_suggests(ctx):
    res = update_pantry("chicken", 1, ctx)
    assert res["status"] == "error"
    assert "chicken breast" in res["suggestions"]


def test_update_pantry_rejects_bad_quantity_and_mode(ctx):
    assert update_pantry("rice", -1, ctx)["status"] == "error"
    assert update_pantry("rice", 1, ctx, mode="multiply")["status"] == "error"


# --- Recipes ----------------------------------------------------------------------------------


def test_search_recipes_default_returns_dinners(ctx):
    res = search_recipes(ctx)
    assert res["status"] == "success"
    assert res["count"] == len(res["recipes"]) <= 10
    assert res["total_matches"] >= res["count"]
    assert res["applied_filters"]["meal_type"] == "dinner"
    assert "r013" in _ids(search_recipes(ctx, limit=30))


def test_search_recipes_auto_applies_saved_allergies(ctx):
    save_preferences(ctx, allergies=["peanut"])
    res = search_recipes(ctx, limit=30)
    assert "r013" not in _ids(res)  # Peanut Noodle Salad
    assert res["applied_filters"]["allergies"] == ["peanut"]
    breakfast = search_recipes(ctx, meal_type="breakfast", limit=30)
    assert "r023" not in _ids(breakfast)  # Banana Peanut Butter Toast


def test_search_recipes_vegetarian_includes_vegan(ctx):
    ids = _ids(search_recipes(ctx, diet="vegetarian", limit=30))
    assert {"r003", "r010", "r014"} <= ids  # vegan + vegetarian-only recipes
    assert "r001" not in ids  # chicken


def test_search_recipes_vegan_excludes_vegetarian_only(ctx):
    ids = _ids(search_recipes(ctx, diet="vegan", limit=30))
    assert "r003" in ids
    assert "r010" not in ids  # risotto has dairy
    assert "r014" not in ids


def test_search_recipes_uses_saved_diet(ctx):
    save_preferences(ctx, diet="gluten_free")
    res = search_recipes(ctx, limit=30)
    assert res["applied_filters"]["diet"] == "gluten_free"
    assert all("gluten_free" in r["diet_tags"] for r in res["recipes"])


def test_search_recipes_query_filter(ctx):
    res = search_recipes(ctx, query="curry", limit=30)
    # Matches names ("Chickpea Coconut Curry") and ingredients ("curry powder" in the dal).
    assert _ids(res) == {"r003", "r007", "r027"}
    multi = search_recipes(ctx, query="mexican black beans", limit=30)
    assert multi["recipes"] and all(r["cuisine"] == "mexican" for r in multi["recipes"])
    assert "r004" in _ids(multi)  # Black Bean Tacos


def test_search_recipes_dislikes_and_extra_exclusions(ctx):
    save_preferences(ctx, disliked_ingredients=["mushrooms"])
    assert "r010" not in _ids(search_recipes(ctx, limit=30))
    assert "r001" not in _ids(search_recipes(ctx, exclude_ingredients=["chicken"], limit=30))


def test_search_recipes_max_prep(ctx):
    res = search_recipes(ctx, max_prep_minutes=20, limit=30)
    assert res["recipes"]
    assert all(r["prep_minutes"] <= 20 for r in res["recipes"])


def test_search_recipes_recently_planned_sorted_last(ctx):
    ctx.state[PAST_MEALS_KEY] = ["Black Bean Tacos"]
    recs = search_recipes(ctx, limit=30)["recipes"]
    assert recs[-1]["name"] == "Black Bean Tacos"
    assert recs[-1]["recently_planned"] is True
    assert not any(r["recently_planned"] for r in recs[:-1])


def test_search_recipes_invalid_meal_type(ctx):
    assert search_recipes(ctx, meal_type="brunch")["status"] == "error"


def test_get_recipe_found_and_missing():
    res = get_recipe("R003")
    assert res["status"] == "success"
    assert res["recipe"]["name"] == "Chickpea Coconut Curry"
    missing = get_recipe("r999")
    assert missing["status"] == "error"
    assert "r999" in missing["error_message"]


# --- Grocery & cost ---------------------------------------------------------------------------


def test_grocery_tools_require_plan(ctx):
    assert build_grocery_list(ctx)["status"] == "error"
    assert estimate_cost(ctx)["status"] == "error"


def test_build_grocery_list_subtracts_pantry_and_groups_by_aisle(ctx):
    # r007 Red Lentil Dal: rice, onion, garlic are in the default pantry.
    save_meal_plan(["r007"], ctx, servings=2)
    res = build_grocery_list(ctx)
    assert res["status"] == "success"
    catalog = prices()
    bought = {i["item"] for items in res["by_aisle"].values() for i in items}
    for aisle, items in res["by_aisle"].items():
        for i in items:
            assert catalog[i["item"]]["aisle"] == aisle
    assert "red lentils" in bought
    assert "rice" not in bought  # fully covered by 1000 g in the pantry
    assert "rice" in {p["item"] for p in res["from_pantry"]}
    assert list(res["by_aisle"]) == sorted(res["by_aisle"])
    assert ctx.state["grocery_list"]["total_cost_usd"] == res["total_cost_usd"]


def test_build_grocery_list_total_equals_sum_of_items(ctx):
    save_meal_plan(["r001", "r003", "r004", "r011"], ctx, servings=3)
    res = build_grocery_list(ctx)
    item_sum = sum(i["est_cost_usd"] for items in res["by_aisle"].values() for i in items)
    assert abs(res["total_cost_usd"] - item_sum) < 0.011


def test_build_grocery_list_empty_pantry_buys_everything(empty_pantry_ctx):
    save_meal_plan(["r007"], empty_pantry_ctx)
    res = build_grocery_list(empty_pantry_ctx)
    bought = {i["item"] for items in res["by_aisle"].values() for i in items}
    assert {"rice", "onion", "garlic", "red lentils"} <= bought
    assert res["from_pantry"] == []


def test_grocery_scales_with_servings(empty_pantry_ctx):
    save_meal_plan(["r004"], empty_pantry_ctx, servings=2)
    two = build_grocery_list(empty_pantry_ctx)["total_cost_usd"]
    save_meal_plan(["r004"], empty_pantry_ctx, servings=4)
    four = build_grocery_list(empty_pantry_ctx)["total_cost_usd"]
    assert abs(four - 2 * two) < 0.05


def test_estimate_cost_reports_pantry_savings(ctx, empty_pantry_ctx):
    save_meal_plan(["r007", "r002"], ctx)
    with_pantry = estimate_cost(ctx)
    assert with_pantry["status"] == "success"
    assert len(with_pantry["per_meal"]) == 2
    assert with_pantry["pantry_savings_usd"] > 0
    assert with_pantry["total_cost_usd"] < with_pantry["cost_before_pantry_usd"]

    save_meal_plan(["r007", "r002"], empty_pantry_ctx)
    no_pantry = estimate_cost(empty_pantry_ctx)
    assert abs(no_pantry["pantry_savings_usd"]) < 0.05
    assert abs(no_pantry["cost_before_pantry_usd"] - with_pantry["cost_before_pantry_usd"]) < 0.01


# --- Allergen normalisation -------------------------------------------------------------------


def test_plural_allergy_is_normalised_and_excluded(ctx):
    prefs = save_preferences(ctx, allergies=["Peanuts"])["preferences"]
    assert prefs["allergies"] == ["peanut"]
    assert "r013" not in _ids(search_recipes(ctx, limit=30))  # Peanut Noodle Salad


def test_eggs_alias_maps_to_egg(ctx):
    prefs = save_preferences(ctx, allergies=["Eggs"])["preferences"]
    assert prefs["allergies"] == ["egg"]
    breakfast = _ids(search_recipes(ctx, meal_type="breakfast", limit=30))
    assert not breakfast & {"r022", "r024", "r025"}  # omelette, avocado toast & eggs, burritos
    assert "r008" not in _ids(search_recipes(ctx, limit=30))  # Shrimp Fried Rice has egg


def test_nuts_alias_covers_tree_nuts_and_peanuts(ctx):
    prefs = save_preferences(ctx, allergies=["nuts"])["preferences"]
    assert prefs["allergies"] == ["peanut", "tree nut"]
    breakfast = _ids(search_recipes(ctx, meal_type="breakfast", limit=30))
    assert "r023" not in breakfast  # Banana Peanut Butter Toast
    assert "r026" not in breakfast  # Almond Berry Yogurt Parfait
    assert "r021" in breakfast  # Overnight Oats are nut-free


def test_raw_allergy_state_is_normalised_at_search_time(ctx):
    # Even if state was written directly (e.g. by an older version), searches stay safe.
    ctx.state[PREFS_KEY] = {"allergies": ["Peanuts"]}
    assert "r013" not in _ids(search_recipes(ctx, limit=30))
