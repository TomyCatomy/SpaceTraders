"""The game's supply chain (`GET /market/supply-chain`): which imports make each export. Global and rarely changing."""
from pydantic import BaseModel, Field


class SupplyChain(BaseModel):
    """`exportToImportMap`: an export good -> the import goods that produce it."""
    exportToImportMap: dict[str, list[str]] = Field(default_factory=dict)

    def inputs(self, good: str) -> list[str]:
        """The imports a market needs to make `good` ([] if it is no export of the chain)."""
        return list(self.exportToImportMap.get(good, []))

    def outputs(self, good: str) -> list[str]:
        """The exports `good` is an input of."""
        return sorted(e for e, imports in self.exportToImportMap.items() if good in imports)
