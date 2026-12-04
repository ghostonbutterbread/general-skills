"""Documentation contract: Bitwarden routes BBH account records to account-management."""

import unittest
from pathlib import Path


BITWARDEN = Path(__file__).resolve().parents[1] / "skills" / "bitwarden"
REGISTRY = "$HARNESS_SHARED_BASE/{normalized-program}/credentials/account_inventory.json"
DEPRECATED_WEB = "~/Shared/web_bounty/{program}/shared/accounts.md"


class BitwardenAccountRoutingTests(unittest.TestCase):
    def test_required_bitwarden_reference_routes_bbh_to_registry(self):
        entry = (BITWARDEN / "SKILL.md").read_text()
        self.assertIn("Read `references/account-storage.md`", entry)
        self.assertIn("follow the lifecycle rules in `references/account-storage.md`", entry)

        reference = (BITWARDEN / "references/account-storage.md").read_text()
        bbh, legacy = reference.split("## Legacy account notes outside BBH", 1)
        self.assertIn("load `account-management`", bbh)
        self.assertIn(REGISTRY, bbh)
        self.assertIn("account_inventory.py", bbh)
        self.assertIn("missing registry", bbh)
        self.assertIn("Do not create or update a parallel account/resource table", bbh)
        self.assertIn("record the non-secret lifecycle/credential-reference", bbh)
        self.assertNotIn(DEPRECATED_WEB, reference)
        self.assertIn("only to non-BBH", legacy)
        self.assertIn("For non-BBH programs only", legacy)
        self.assertIn("Update the target account/resource table", legacy)
        self.assertIn("legacy account/resource table", legacy)
        self.assertIn("For BBH, use `account-management`", legacy)


if __name__ == "__main__":
    unittest.main()
