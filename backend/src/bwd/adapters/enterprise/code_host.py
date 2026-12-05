from bwd.ports.code_host import ComputedGitDiff, MrLifecycleSnapshot


class EnterpriseCodeHost:
    def get_mr_lifecycle(self, repo_id: str, mr_iid: str) -> MrLifecycleSnapshot:
        raise NotImplementedError("EnterpriseCodeHost is not configured")

    def compute_commit_diff(self, repo_id: str, base_sha: str, head_sha: str) -> ComputedGitDiff:
        raise NotImplementedError("EnterpriseCodeHost is not configured")
