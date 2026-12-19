from __future__ import annotations

import sqlite3
from dataclasses import asdict, dataclass
from typing import Protocol


CRITICAL_CONTRAINDICATIONS = {"pregnancy", "active_rosacea", "open_wounds"}


@dataclass(frozen=True)
class Product:
    id: int
    name: str
    price: float
    rating: float
    shop_url: str


@dataclass
class ProductData:
    ingredient_weights: dict[str, float]
    review_sentiment: dict[str, float]


@dataclass(frozen=True)
class ProductScore:
    product: Product
    score: float


@dataclass(frozen=True)
class RankedProduct:
    name: str
    price: float
    rating: float
    score: float
    shop_url: str


class CriticalContraindication(Exception):
    def __init__(self, items: list[str]):
        super().__init__(", ".join(items))
        self.items = items


class ProductFinder(Protocol):
    def find_products(self, skin_type: str, price_range: tuple[float, float]) -> list[Product]: ...


class ProductDetailsReader(Protocol):
    def find_ingredients_and_reviews(self, product_ids: list[int]) -> dict[int, ProductData]: ...


class ScoreRule(Protocol):
    def score(self, data: ProductData, concerns: list[str]) -> float: ...


class IngredientRule:
    def score(self, data: ProductData, concerns: list[str]) -> float:
        if not concerns:
            return 0.0
        total = sum(data.ingredient_weights.get(c, 0.0) for c in concerns)
        return min(1.0, total / len(concerns))


class ReviewRule:
    def score(self, data: ProductData, concerns: list[str]) -> float:
        if not concerns:
            return 0.0
        total = sum(data.review_sentiment.get(c, 0.0) for c in concerns)
        return min(1.0, total / len(concerns))


class ProductAnalyzer:
    def __init__(self, details: ProductDetailsReader, rules: list[ScoreRule]):
        self._details = details
        self._rules = rules

    def evaluate(self, products: list[Product], concerns: list[str]) -> list[ProductScore]:
        data = self._details.find_ingredients_and_reviews([p.id for p in products])
        return [
            ProductScore(p, sum(r.score(data[p.id], concerns) for r in self._rules) / len(self._rules))
            for p in products
        ]


class RecommendationService:
    def __init__(self, finder: ProductFinder, analyzer: ProductAnalyzer):
        self._finder = finder
        self._analyzer = analyzer

    def recommend(self, skin_type, concerns, price_range, contraindications) -> list[RankedProduct]:
        critical = self._check_contraindications(contraindications)
        if critical:
            raise CriticalContraindication(critical)
        products = self._finder.find_products(skin_type, price_range)
        scores = self._analyzer.evaluate(products, concerns)
        return self._rank_products(scores)

    def _check_contraindications(self, items: list[str]) -> list[str]:
        return [i for i in items if i in CRITICAL_CONTRAINDICATIONS]

    def _rank_products(self, scores: list[ProductScore]) -> list[RankedProduct]:
        best_first = sorted(scores, key=lambda s: s.score, reverse=True)
        return [
            RankedProduct(s.product.name, s.product.price, s.product.rating, round(s.score, 2), s.product.shop_url)
            for s in best_first
        ]


class RecommendationController:
    def __init__(self, service: RecommendationService):
        self._service = service

    def post_recommendations(self, body: dict) -> tuple[int, dict]:
        try:
            items = self._service.recommend(
                body["skinType"],
                body["concerns"],
                tuple(body["priceRange"]),
                body["contraindications"],
            )
        except CriticalContraindication as e:
            return 422, {"notice": f"Подбор остановлен, обратитесь к специалисту: {', '.join(e.items)}"}
        return 200, {"items": [asdict(i) for i in items]}


def placeholders(n: int) -> str:
    return ",".join("?" * n)


class SqliteCatalogRepository:
    def __init__(self, conn: sqlite3.Connection):
        self._conn = conn

    def find_products(self, skin_type: str, price_range: tuple[float, float]) -> list[Product]:
        rows = self._conn.execute(
            "SELECT id, name, price, rating, shop_url FROM products "
            "WHERE skin_type = ? AND price BETWEEN ? AND ?",
            (skin_type, *price_range),
        )
        return [Product(*r) for r in rows]

    def find_ingredients_and_reviews(self, product_ids: list[int]) -> dict[int, ProductData]:
        result = {pid: ProductData({}, {}) for pid in product_ids}
        if not product_ids:
            return result
        marks = placeholders(len(product_ids))
        for pid, concern, weight in self._conn.execute(
            "SELECT pi.product_id, ie.concern, SUM(ie.weight) FROM product_ingredients pi "
            "JOIN ingredient_effects ie ON ie.ingredient_id = pi.ingredient_id "
            f"WHERE pi.product_id IN ({marks}) GROUP BY pi.product_id, ie.concern",
            product_ids,
        ):
            result[pid].ingredient_weights[concern] = weight
        for pid, aspect, sentiment in self._conn.execute(
            f"SELECT product_id, aspect, sentiment FROM review_aspects WHERE product_id IN ({marks})",
            product_ids,
        ):
            result[pid].review_sentiment[aspect] = sentiment
        return result


def create_demo_db() -> sqlite3.Connection:
    conn = sqlite3.connect(":memory:")
    conn.executescript(
        """
        CREATE TABLE products (id INTEGER PRIMARY KEY, name TEXT NOT NULL, skin_type TEXT NOT NULL,
                               price REAL NOT NULL, rating REAL, shop_url TEXT NOT NULL);
        CREATE TABLE ingredients (id INTEGER PRIMARY KEY, inci_name TEXT NOT NULL UNIQUE);
        CREATE TABLE product_ingredients (product_id INTEGER NOT NULL, ingredient_id INTEGER NOT NULL,
                                          PRIMARY KEY (product_id, ingredient_id));
        CREATE TABLE ingredient_effects (id INTEGER PRIMARY KEY, ingredient_id INTEGER NOT NULL,
                                         concern TEXT NOT NULL, weight REAL NOT NULL);
        CREATE TABLE review_aspects (id INTEGER PRIMARY KEY, product_id INTEGER NOT NULL,
                                     aspect TEXT NOT NULL, sentiment REAL NOT NULL);
        INSERT INTO products VALUES
          (1, 'Крем Матирующий', 'oily', 1200, 4.6, 'https://shop.example/1'),
          (2, 'Гель Балансирующий', 'oily', 1800, 4.3, 'https://shop.example/2'),
          (3, 'Крем Люкс', 'oily', 6500, 4.8, 'https://shop.example/3'),
          (4, 'Крем Питательный', 'dry', 1500, 4.5, 'https://shop.example/4');
        INSERT INTO ingredients VALUES (1, 'Niacinamide'), (2, 'Salicylic Acid'), (3, 'Hyaluronic Acid');
        INSERT INTO product_ingredients VALUES (1, 1), (1, 2), (2, 1), (2, 3), (3, 1), (4, 3);
        INSERT INTO ingredient_effects VALUES
          (1, 1, 'acne', 0.5), (2, 2, 'acne', 0.6), (3, 1, 'pigmentation', 0.4),
          (4, 3, 'dehydration', 0.8), (5, 3, 'wrinkles', 0.3);
        INSERT INTO review_aspects VALUES
          (1, 1, 'acne', 0.8), (2, 2, 'acne', 0.5), (3, 2, 'dehydration', 0.7),
          (4, 3, 'acne', 0.9), (5, 4, 'dehydration', 0.9);
        """
    )
    return conn


def build_controller() -> RecommendationController:
    repository = SqliteCatalogRepository(create_demo_db())
    analyzer = ProductAnalyzer(repository, [IngredientRule(), ReviewRule()])
    return RecommendationController(RecommendationService(repository, analyzer))


if __name__ == "__main__":
    controller = build_controller()
    request = {"skinType": "oily", "concerns": ["acne"], "priceRange": [500, 3000], "contraindications": []}
    print("POST /recommendations", request)
    print(controller.post_recommendations(request))
    blocked = {**request, "contraindications": ["pregnancy"]}
    print("POST /recommendations", blocked)
    print(controller.post_recommendations(blocked))
