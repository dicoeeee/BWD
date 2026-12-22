"""Deterministic offline contract peer. The UI labels this adapter explicitly."""

from bwd.ports.discussion_agent import (
    DiscussionAgentPort,
    DiscussionAnswer,
    DiscussionPrompt,
    DiscussionReceipt,
    DraftEdit,
)


class DemoDiscussionAgent(DiscussionAgentPort):
    def run(
        self, workspace: str, external_id: str | None, prompt: DiscussionPrompt
    ) -> DiscussionReceipt:
        refs = prompt.evidence[:1]
        constraints = [t.message for t in prompt.history if t.kind == "constraint"]
        if prompt.kind == "constraint":
            constraints.append(prompt.message)
        edits: tuple[DraftEdit, ...] = ()
        if prompt.kind == "draft":
            for path, content in prompt.files.items():
                if path.endswith(".md") and content.strip():
                    edits = (
                        DraftEdit(
                            path=path,
                            before=content,
                            after=content.rstrip()
                            + "\n\n"
                            + (constraints[-1] if constraints else prompt.message)
                            + "\n",
                        ),
                    )
                    break
        text = "演示研判。"
        if refs:
            text += refs[0].label + "记载：" + refs[0].text[:220]
        text += (
            "。已记录的兼容条件：" + "、".join(constraints)
            if constraints
            else "。当前还需核对适用条件。"
        )
        if edits:
            text += "已按条件形成文件草案。"
        return DiscussionReceipt(
            external_id=external_id or workspace,
            continuity="resumed" if external_id else "new",
            answer=DiscussionAnswer(answer=text, citations=tuple(r.ref for r in refs), edits=edits),
        )
