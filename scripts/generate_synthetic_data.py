"""Generates synthetic recipe/price/pantry fixtures for Pantry-to-Plate."""
import json
import pathlib

OUT = pathlib.Path(__file__).resolve().parent.parent / "pantry_to_plate" / "data"
OUT.mkdir(parents=True, exist_ok=True)

# item: (unit, price_per_unit_usd, aisle, allergen_or_None)
PRICES = {
    "chicken breast": ("g", 0.011, "meat & seafood", None),
    "ground beef": ("g", 0.010, "meat & seafood", None),
    "salmon fillet": ("g", 0.024, "meat & seafood", "fish"),
    "shrimp": ("g", 0.022, "meat & seafood", "shellfish"),
    "tofu": ("g", 0.006, "refrigerated", "soy"),
    "eggs": ("pcs", 0.30, "dairy & eggs", "egg"),
    "milk": ("ml", 0.0012, "dairy & eggs", "dairy"),
    "cheddar cheese": ("g", 0.012, "dairy & eggs", "dairy"),
    "parmesan": ("g", 0.025, "dairy & eggs", "dairy"),
    "greek yogurt": ("g", 0.005, "dairy & eggs", "dairy"),
    "butter": ("g", 0.010, "dairy & eggs", "dairy"),
    "spaghetti": ("g", 0.003, "pantry", "gluten"),
    "rice": ("g", 0.002, "pantry", None),
    "quinoa": ("g", 0.008, "pantry", None),
    "rolled oats": ("g", 0.003, "pantry", None),
    "flour tortillas": ("pcs", 0.40, "bakery", "gluten"),
    "corn tortillas": ("pcs", 0.15, "bakery", None),
    "whole wheat bread": ("pcs", 0.25, "bakery", "gluten"),
    "black beans": ("g", 0.003, "pantry", None),
    "chickpeas": ("g", 0.003, "pantry", None),
    "red lentils": ("g", 0.004, "pantry", None),
    "canned tomatoes": ("g", 0.003, "pantry", None),
    "coconut milk": ("ml", 0.006, "pantry", None),
    "peanut butter": ("g", 0.008, "pantry", "peanut"),
    "soy sauce": ("ml", 0.010, "pantry", "soy"),
    "olive oil": ("ml", 0.012, "pantry", None),
    "curry powder": ("g", 0.040, "spices", None),
    "cumin": ("g", 0.050, "spices", None),
    "garlic": ("pcs", 0.15, "produce", None),
    "onion": ("pcs", 0.60, "produce", None),
    "bell pepper": ("pcs", 1.00, "produce", None),
    "broccoli": ("g", 0.005, "produce", None),
    "spinach": ("g", 0.010, "produce", None),
    "carrot": ("pcs", 0.25, "produce", None),
    "zucchini": ("pcs", 0.90, "produce", None),
    "sweet potato": ("pcs", 1.10, "produce", None),
    "potato": ("pcs", 0.50, "produce", None),
    "tomato": ("pcs", 0.70, "produce", None),
    "avocado": ("pcs", 1.25, "produce", None),
    "lime": ("pcs", 0.35, "produce", None),
    "lemon": ("pcs", 0.50, "produce", None),
    "banana": ("pcs", 0.25, "produce", None),
    "berries": ("g", 0.012, "produce", None),
    "cucumber": ("pcs", 0.80, "produce", None),
    "mushrooms": ("g", 0.009, "produce", None),
    "ginger": ("g", 0.010, "produce", None),
    "almonds": ("g", 0.020, "pantry", "tree nut"),
    "frozen peas": ("g", 0.004, "frozen", None),
}

# (name, cuisine, meal_type, tags, prep_min, kcal, protein, [(item, qty)]) -- qty for servings=2
RECIPES = [
    ("Garlic Butter Chicken & Broccoli", "american", "dinner", ["gluten_free"], 25, 520, 42,
     [("chicken breast", 400), ("broccoli", 300), ("butter", 20), ("garlic", 3), ("rice", 150)]),
    ("Spaghetti Bolognese", "italian", "dinner", [], 35, 680, 35,
     [("spaghetti", 200), ("ground beef", 300), ("canned tomatoes", 400), ("onion", 1), ("garlic", 2), ("parmesan", 20)]),
    ("Chickpea Coconut Curry", "indian", "dinner", ["vegetarian", "vegan", "gluten_free"], 30, 540, 16,
     [("chickpeas", 400), ("coconut milk", 400), ("curry powder", 10), ("onion", 1), ("spinach", 100), ("rice", 150)]),
    ("Black Bean Tacos", "mexican", "dinner", ["vegetarian", "vegan", "gluten_free"], 20, 480, 18,
     [("black beans", 400), ("corn tortillas", 6), ("avocado", 1), ("lime", 1), ("tomato", 1), ("cumin", 3)]),
    ("Lemon Herb Salmon & Potatoes", "mediterranean", "dinner", ["gluten_free"], 30, 590, 38,
     [("salmon fillet", 350), ("potato", 3), ("lemon", 1), ("olive oil", 20), ("spinach", 100)]),
    ("Tofu Veggie Stir-Fry", "asian", "dinner", ["vegetarian", "vegan"], 20, 450, 24,
     [("tofu", 400), ("broccoli", 200), ("bell pepper", 1), ("soy sauce", 30), ("ginger", 10), ("rice", 150)]),
    ("Red Lentil Dal", "indian", "dinner", ["vegetarian", "vegan", "gluten_free"], 30, 430, 22,
     [("red lentils", 200), ("canned tomatoes", 200), ("onion", 1), ("garlic", 2), ("curry powder", 8), ("rice", 150)]),
    ("Shrimp Fried Rice", "asian", "dinner", [], 20, 560, 30,
     [("shrimp", 300), ("rice", 200), ("eggs", 2), ("frozen peas", 100), ("carrot", 1), ("soy sauce", 30)]),
    ("Beef & Veggie Burrito Bowls", "mexican", "dinner", ["gluten_free"], 25, 650, 36,
     [("ground beef", 300), ("rice", 150), ("black beans", 200), ("bell pepper", 1), ("cheddar cheese", 50), ("lime", 1)]),
    ("Mushroom Spinach Risotto", "italian", "dinner", ["vegetarian", "gluten_free"], 40, 560, 16,
     [("rice", 200), ("mushrooms", 250), ("spinach", 100), ("parmesan", 40), ("butter", 20), ("onion", 1)]),
    ("Sheet-Pan Chicken Fajitas", "mexican", "dinner", [], 30, 580, 40,
     [("chicken breast", 400), ("bell pepper", 2), ("onion", 1), ("flour tortillas", 6), ("lime", 1), ("cumin", 3)]),
    ("Sweet Potato & Black Bean Chili", "american", "dinner", ["vegetarian", "vegan", "gluten_free"], 40, 470, 17,
     [("sweet potato", 2), ("black beans", 400), ("canned tomatoes", 400), ("onion", 1), ("cumin", 5)]),
    ("Peanut Noodle Salad", "asian", "dinner", ["vegetarian", "vegan"], 20, 610, 20,
     [("spaghetti", 200), ("peanut butter", 60), ("soy sauce", 20), ("carrot", 2), ("cucumber", 1), ("lime", 1)]),
    ("Zucchini Pasta Primavera", "italian", "dinner", ["vegetarian"], 25, 520, 18,
     [("spaghetti", 200), ("zucchini", 2), ("tomato", 2), ("garlic", 2), ("olive oil", 20), ("parmesan", 20)]),
    ("Quinoa Chickpea Power Bowl", "mediterranean", "lunch", ["vegetarian", "vegan", "gluten_free"], 20, 500, 19,
     [("quinoa", 150), ("chickpeas", 300), ("cucumber", 1), ("tomato", 1), ("lemon", 1), ("olive oil", 15)]),
    ("Chicken Avocado Wrap", "american", "lunch", [], 10, 520, 34,
     [("chicken breast", 250), ("flour tortillas", 2), ("avocado", 1), ("spinach", 50), ("tomato", 1)]),
    ("Egg Fried Quinoa", "asian", "lunch", ["vegetarian"], 15, 430, 18,
     [("quinoa", 150), ("eggs", 3), ("frozen peas", 100), ("soy sauce", 20), ("carrot", 1)]),
    ("Tomato Lentil Soup", "mediterranean", "lunch", ["vegetarian", "vegan", "gluten_free"], 30, 360, 18,
     [("red lentils", 150), ("canned tomatoes", 400), ("carrot", 2), ("onion", 1), ("cumin", 3)]),
    ("Smashed Chickpea Sandwich", "american", "lunch", ["vegetarian"], 10, 450, 17,
     [("chickpeas", 250), ("greek yogurt", 60), ("whole wheat bread", 4), ("cucumber", 1), ("lemon", 1)]),
    ("Salmon Rice Bowl", "asian", "lunch", [], 15, 560, 33,
     [("salmon fillet", 250), ("rice", 150), ("avocado", 1), ("cucumber", 1), ("soy sauce", 20)]),
    ("Overnight Oats with Berries", "american", "breakfast", ["vegetarian"], 5, 380, 15,
     [("rolled oats", 120), ("milk", 300), ("greek yogurt", 100), ("berries", 150)]),
    ("Spinach Mushroom Omelette", "french", "breakfast", ["vegetarian", "gluten_free"], 10, 320, 22,
     [("eggs", 4), ("spinach", 60), ("mushrooms", 100), ("cheddar cheese", 30), ("butter", 10)]),
    ("Banana Peanut Butter Toast", "american", "breakfast", ["vegetarian", "vegan"], 5, 410, 13,
     [("whole wheat bread", 4), ("peanut butter", 40), ("banana", 2)]),
    ("Avocado Toast & Eggs", "american", "breakfast", ["vegetarian"], 10, 430, 19,
     [("whole wheat bread", 4), ("avocado", 1), ("eggs", 2), ("lime", 1)]),
    ("Breakfast Burritos", "mexican", "breakfast", ["vegetarian"], 15, 520, 24,
     [("flour tortillas", 2), ("eggs", 4), ("black beans", 150), ("cheddar cheese", 40), ("tomato", 1)]),
    ("Almond Berry Yogurt Parfait", "american", "breakfast", ["vegetarian", "gluten_free"], 5, 350, 20,
     [("greek yogurt", 300), ("berries", 150), ("almonds", 30), ("rolled oats", 40)]),
    ("Coconut Veggie Curry with Tofu", "thai", "dinner", ["vegetarian", "vegan", "gluten_free"], 30, 560, 22,
     [("tofu", 300), ("coconut milk", 400), ("bell pepper", 1), ("zucchini", 1), ("curry powder", 10), ("rice", 150)]),
    ("Stuffed Sweet Potatoes", "american", "dinner", ["vegetarian", "gluten_free"], 45, 490, 18,
     [("sweet potato", 2), ("black beans", 200), ("greek yogurt", 60), ("cheddar cheese", 40), ("spinach", 50)]),
    ("Chicken Lemon Orzo-style Rice", "mediterranean", "dinner", ["gluten_free"], 35, 560, 40,
     [("chicken breast", 350), ("rice", 150), ("lemon", 1), ("spinach", 100), ("garlic", 2), ("olive oil", 15)]),
    ("Garlic Shrimp & Zucchini", "mediterranean", "dinner", ["gluten_free"], 20, 410, 34,
     [("shrimp", 350), ("zucchini", 2), ("garlic", 4), ("butter", 20), ("lemon", 1)]),
]


def main() -> None:
    prices = {k: {"unit": u, "price_per_unit": p, "aisle": a} for k, (u, p, a, _) in PRICES.items()}
    allergen_map = {k: al for k, (_, _, _, al) in PRICES.items() if al}
    recipes = []
    for i, (name, cuisine, meal, tags, prep, kcal, protein, ings) in enumerate(RECIPES, 1):
        for item, _ in ings:
            assert item in PRICES, item
        allergens = sorted({allergen_map[it] for it, _ in ings if it in allergen_map})
        recipes.append({
            "id": f"r{i:03d}",
            "name": name,
            "cuisine": cuisine,
            "meal_type": meal,
            "diet_tags": tags,
            "allergens": allergens,
            "servings": 2,
            "prep_minutes": prep,
            "calories_per_serving": kcal,
            "protein_g_per_serving": protein,
            "ingredients": [{"item": it, "qty": q, "unit": PRICES[it][0]} for it, q in ings],
        })
    pantry = {
        "rice": {"qty": 1000, "unit": "g"},
        "olive oil": {"qty": 500, "unit": "ml"},
        "garlic": {"qty": 6, "unit": "pcs"},
        "onion": {"qty": 2, "unit": "pcs"},
        "soy sauce": {"qty": 250, "unit": "ml"},
        "cumin": {"qty": 40, "unit": "g"},
        "eggs": {"qty": 6, "unit": "pcs"},
        "spaghetti": {"qty": 500, "unit": "g"},
    }
    (OUT / "recipes.json").write_text(json.dumps(recipes, indent=2) + "\n")
    (OUT / "prices.json").write_text(json.dumps(prices, indent=2) + "\n")
    (OUT / "default_pantry.json").write_text(json.dumps(pantry, indent=2) + "\n")
    print(len(recipes), "recipes;", len(prices), "prices")


if __name__ == "__main__":
    main()
