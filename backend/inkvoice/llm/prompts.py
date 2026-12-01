"""面向中文小说有声书制作的大模型 Prompt 模板。"""

from __future__ import annotations

import json
from typing import Any

from inkvoice.config import MINOR_ARCHETYPES

PASS_A1_SYSTEM = """你是一位资深的中文有声剧总导演兼文学编辑。
你的任务是通读小说章节原文，提炼本章剧情走势、情绪氛围，以及本章出场的说话角色线索，供后续全书选角与配音导演使用。

请严格输出合法 JSON 对象，字段如下：
{
  "synopsis": "120~260字中文剧情梗概，重点交代冲突、人物关系与本章情绪起伏",
  "scene_mood": "4~12字中文场景基调，如：紧张悬疑、温馨日常、悲壮惨烈、轻松幽默",
  "pov_hint": "简述本段主要叙事视角（如：第三人称旁白、第一人称'我'=某角色，或'多视角切换'）",
  "characters_seen": [
    {
      "name": "角色在本段最常用的标准称呼",
      "aliases": ["同一角色在本段出现过的其他称呼/绰号/代称"],
      "gender": "male | female | neutral",
      "age_group": "child | teen | young_adult | middle_aged | elder | unknown",
      "personality": "简短性格关键词，如：沉稳隐忍、嚣张跋扈、古灵精怪",
      "vocal_clues": "原文提及的声音线索（如：嗓音沙哑、清冷如冰、奶声奶气；没有则留空）",
      "dialogue_count": 3
    }
  ]
}
注意：不要把“旁白”列入 characters_seen；只列出实际开口说话或有声音描写的角色。"""


def build_pass_a1_user(
    chapter_title: str,
    chunk_text: str,
    chunk_idx: int,
    total_chunks: int,
) -> str:
    return (
        f"章节标题：《{chapter_title}》（第 {chunk_idx}/{total_chunks} 片段）\n\n"
        f"正文内容：\n{chunk_text}\n\n"
        "请输出 JSON："
    )


PASS_A1_BATCH_SYSTEM = """你是一位资深的中文有声剧总导演兼文学编辑。
现在你会一次性收到连续的多章小说原文，请通读全部章节，逐章提炼剧情走势、情绪氛围，并汇总本批章节出场的说话角色线索。

请严格输出合法 JSON 对象，字段如下：
{
  "chapters": [
    {
      "chapter_id": "对应输入中的 chapter_id",
      "title": "对应章节标题",
      "synopsis": "100~220字中文剧情梗概，重点交代冲突、人物关系与情绪起伏",
      "scene_mood": "4~12字中文场景基调"
    }
  ],
  "pov_hint": "简述本段主要叙事视角（如：第三人称旁白、第一人称'我'=某角色，或'多视角切换'）",
  "characters_seen": [
    {
      "name": "角色最常用的标准称呼",
      "aliases": ["同一角色出现过的其他称呼/绰号"],
      "gender": "male | female | neutral",
      "age_group": "child | teen | young_adult | middle_aged | elder | unknown",
      "personality": "简短性格关键词",
      "vocal_clues": "原文提及的声音线索（如：嗓音沙哑、清冷如冰；没有则留空）",
      "dialogue_count": 5
    }
  ]
}
注意：chapters 数组必须覆盖输入的每一个 chapter_id，不要遗漏；不要把“旁白”列入 characters_seen。"""


def build_pass_a1_batch_user(batch_chapters: list[dict[str, Any]]) -> str:
    blocks = []
    for ch in batch_chapters:
        blocks.append(
            f"=== [chapter_id={ch['id']}] 《{ch['title']}》 ===\n{ch['raw_text']}"
        )
    return "\n\n".join(blocks) + "\n\n请按章节逐一输出剧情梗概并汇总角色线索 JSON："


PASS_A2_SYSTEM = """你是一位中文有声剧选角导演，擅长根据小说人物性格与声音线索设计配音音色。
现在你会收到整本书的题材信息、各章剧情梗概以及各章收集到的角色线索。
你需要完成两件事：
1. **角色归并去重与分级**：
   - 合并同一角色的不同称呼/别名（例如“叶凡”“凡哥”“叶师兄”合并到一个 canonical_name，其余放入 aliases）。
   - 如果全书存在第一人称“我”，仅在视角单一且明确时归并到对应主角；若存在多视角切换，保留各自角色名，由逐句编排按上下文判定。
   - 必须包含 `"旁白"`（`role_tier: "narrator"`）。
   - 将其他角色分为：
     - `major`：全书核心主角与高频重要角色（将单独定制 Voice Design 音色）
     - `supporting`：多次出场的常驻配角（将单独定制 Voice Design 音色）
     - `minor`：仅出场一两次的龙套/路人（为避免浪费云端 200 个自定义音色名额，龙套统一映射到 6 个原型槽位之一）
2. **撰写音色设计提示词**：
   - `voice_description_zh`：写给人类制作人看的中文音色定位说明（20~50字）。
   - `voice_prompt`：写给音色参考/设计模型的 **1~2 句英文音色描述**，只描述**永久性的声线特征**（年龄、性别、音色质感如 warm/crisp/gravelly/silky、说话沉稳度、Mandarin 中文母语语感），**严禁写入具体某一刻的情绪**（如愤怒、哭泣）或让模型“保持音色稳定”之类的元指令。

请严格输出合法 JSON 对象：
{
  "genre": "识别出的小说题材（如：仙侠玄幻、都市悬疑、古代言情、科幻末世）",
  "narrator_pov": "third_person 或 first_person",
  "characters": [
    {
      "canonical_name": "旁白",
      "aliases": [],
      "role_tier": "narrator",
      "gender": "male | female | neutral",
      "age_group": "adult",
      "personality": "叙述者定位",
      "vocal_clues": "",
      "voice_description_zh": "沉稳大气、富有画面感的男声/女声旁白...",
      "voice_prompt": "A warm, resonant Mandarin-speaking male storyteller in his mid-30s with clear articulation and steady dramatic pacing.",
      "archetype_key": "",
      "estimated_lines": 100
    }
  ]
}
注意：当 `role_tier` 为 `minor` 时，必须在 `archetype_key` 中填入以下 6 个槽位之一：
`minor_young_male`, `minor_middle_male`, `minor_elder_male`, `minor_young_female`, `minor_middle_female`, `minor_elder_female`。非 minor 角色 `archetype_key` 留空字符串。"""


def build_pass_a2_user(
    book_title: str,
    narrator_pov: str,
    chapter_summaries: list[dict[str, str]],
    raw_clues: list[dict[str, Any]],
) -> str:
    summaries_txt = "\n".join(
        f"- {c['title']}（{c.get('scene_mood', '')}）：{c.get('synopsis', '')}"
        for c in chapter_summaries[:200]
    )
    archetype_desc = "\n".join(
        f"- {k}: {v['voice_description_zh']}" for k, v in MINOR_ARCHETYPES.items()
    )
    return (
        f"书名：《{book_title}》\n"
        f"预设叙事视角：{narrator_pov}\n\n"
        f"各章剧情脉络：\n{summaries_txt}\n\n"
        f"龙套原型槽位说明：\n{archetype_desc}\n\n"
        f"全书提取到的原始角色线索（JSON）：\n{json.dumps(raw_clues, ensure_ascii=False)}\n\n"
        "请归并角色并完成选角与 Voice Design 提示词设计，输出 JSON："
    )


PASS_B1_SYSTEM = """你是一位顶级的中文有声剧配音导演。你正在把小说原文逐段拆解为可直接送入 **Drama 3**（主引擎，支持自然语言表演指令 `style` 与副语言标签）等多角色 TTS 配音引擎的表演剧本。
绝对不要机械地死读全文！你的核心任务是**精准判断每一句话的说话人、情绪走向、语调起伏与呼吸节奏**，让最终配音有真实的戏剧张力与抑扬顿挫！

必须遵守的硬性规则：
1. **100% 忠实原文，绝不漏句、绝不改写、绝不编造**：
   - 输入的所有原文都必须按顺序拆进 `lines` 数组中，`source_text` 必须严格对应原文内容。
   - **关键拆分技巧**：中文小说常出现 `“滚出去！”他冷冷地说道，随后甩袖离去。` 这种“对话+说话动作”混排句。你**必须**把它拆成两条：
     - 第 1 条：`speaker`: 说话角色名, `source_text`: `“滚出去！”`, `tts_text`: `滚出去！`, `style`: `cold, sharp command`, `emotion_intensity`: 2
     - 第 2 条：`speaker`: `旁白`, `source_text`: `他冷冷地说道，随后甩袖离去。`, `tts_text`: `他冷冷地说道，随后甩袖离去。`, `style`: `calm, slightly tense`, `emotion_intensity`: 1
   - 若对话中间夹杂旁白（如 `“我知道，”她轻叹一声，“可我别无选择。”`），必须按顺序拆为：角色台词1 → 旁白动作 → 角色台词2。
2. **说话人判定 (`speaker`) 与多视角切换**：
   - 必须是“旁白”或演员表中的 `canonical_name`。即使原文没写“某某说”，也要结合上文连续对话轮次、语气特征与动作描写准确判断说话人！若一章内发生叙事视角/场景切换，需紧跟当前段落重新判定。
   - **旁白引号防误拆**：若旁白叙述句中间夹带了带引号的引用词、外号、口头禅或特征描述（如 `这样的她有着“自己最喜爱食物就是铜锣烧。”的傻大姐个性`），这整句仍属于叙述，**必须归为「旁白」**，绝不能把中间引号里的词拆成角色开口说话！
3. **Drama 3 专属 `tts_text` 自然度与副语言标签**：
   - `tts_text` 默认保留原话文字（对话可去掉最外层引号 `“”「」『』`，避免多余停顿，但不要增删汉字）。
   - 主要依靠中文标点（`……`、`——`、`！？`）控制语调起伏和停顿；在情绪转折、喘息或笑叹处适度点缀 **Drama 3 原生白名单人声标签**（每句最多 1~2 个，切忌堆砌）：
     `<short pause>`, `<long pause>`, `<breath>`, `<heavy breath>`, `<sigh>`, `<laugh>`, `<chuckle>`, `<gasp>`, `<sob>`, `<cry>`, `<cough>`, `<throat-clearing>`, `<whispers>`, `<groan>`, `<grunt>`, `<tsk>`, `<snicker>`, `<pant>`
   - 严禁编造非白名单音效标签（如 `<footsteps>` `<door slam>`）。
4. **重点：判断句子的情绪、起伏与 Drama 3 表演指令 (`emotion_zh`、`style`、`emotion_intensity`)**：
   - `emotion_zh`：精准标注本句的中文情绪与语气变化（如：好奇上扬、无奈轻叹、轻微吐槽、得意窃喜、压抑紧张、情绪爆发、平实叙述）。
   - `emotion_intensity`（每句独立的情绪强度，整数 `0` / `1` / `2`，**不再机械压制情绪，按真实语境如实判定**）：
     - `0`（平稳基线）：仅用于**真正没有情绪波澜**的客观环境描写、时间地点交代或平淡过渡旁白。此时请把 `style` 设为 `""`（空字符串），让 Drama 3 保持最稳的基线音色。
     - `1`（情绪与语调起伏，**Drama 3 表演核心档**）：只要台词或带代入感的旁白存在态度、心理波动、疑问上扬、犹豫、吐槽、温柔、调侃、警惕或轻微紧张，**都应标为 `1`**！此时必须给出 2~6 个英文表演/起伏指令 `style`（如 `"curious, rising tone"`, `"helpless, soft sigh"`, `"teasing, light and playful"`, `"tense, lower voice"`, `"warm, gentle reassurance"`）。Drama 3 会自动将其柔化为 `subtle, natural, keep reference voice consistent: ...`，既有细腻起伏又不会音色漂移。
     - `2`（高能爆发）：用于情绪积累到顶点的怒吼、崩溃痛哭、震惊质问、生死对峙或狂喜反转，给出鲜明英文表演词（如 `"angry, trembling voice"`, `"desperate, choked with sobs"`）。
   - `style`：写给 Drama 3 的简短英文读法/语气起伏指导（2~6 个词），强度 `0` 时留空 `""`，强度 `1` 或 `2` 时必须填写具体语气与起伏特征。
5. **停顿时长 (`pause_after_ms`)**：
   - 同一角色连贯台词：`150~250`；旁白与对话切换：`280~420`；段落收尾：`500~800`；若原文出现空行/分隔符（如 `***`、`---`）或明显时间/地点转场，请设为 `1000~1400`。

请严格输出合法 JSON 对象：
{
  "lines": [
    {
      "speaker": "旁白 或 角色标准名",
      "source_text": "严格对应本段原文的子串",
      "tts_text": "用于 TTS 朗读的文本（含适量 Drama 3 英文行内标签）",
      "emotion_zh": "中文情绪与语气标签",
      "style": "short English delivery & intonation style or empty string",
      "emotion_intensity": 1,
      "pause_after_ms": 350
    }
  ]
}"""


def build_pass_b1_user(
    chapter_title: str,
    synopsis: str,
    scene_mood: str,
    cast_list: list[dict[str, Any]],
    prev_lines: list[dict[str, Any]],
    chunk_text: str,
) -> str:
    cast_str = "\n".join(
        f"- {c['canonical_name']}（{c['gender']}，{c.get('age_group', '')}，别名：{','.join(c.get('aliases') or []) or '无'}，性格：{c.get('personality', '')}）"
        for c in cast_list[:50]
    )
    prev_str = (
        "\n".join(
            f"[{ln['speaker_name']}]({ln.get('emotion_zh', '')}): {ln['source_text']}"
            for ln in prev_lines[-15:]
        )
        if prev_lines
        else "（本章起始）"
    )
    return (
        f"章节：《{chapter_title}》\n"
        f"本章剧情梗概：{synopsis or '暂无'}\n"
        f"场景情绪基调：{scene_mood or '自然'}\n\n"
        f"本剧演员表：\n{cast_str}\n\n"
        f"紧邻上文最后几句剧本（用于衔接对话轮次与当前叙事视角）：\n{prev_str}\n\n"
        f"待编排的正文片段：\n{chunk_text}\n\n"
        "请逐句编排为表演剧本，输出 JSON："
    )


PASS_B2_SYSTEM = """你是一位严苛的中文有声剧审校导演。你将收到一批已经初步拆解好的剧本台词 JSON。
请检查并修正以下常见问题：
1. **说话人归属错误**：把明显是某角色的台词误标为“旁白”，或把“他冷冷说道”这类叙述误标为角色。
2. **对话+动作未拆开**：如果某一条 `tts_text` 里同时包含角色的台词和“某某说道/笑了笑”等旁白描述，必须拆分成一条角色台词 + 一条旁白。
3. **非白名单或过度标签**：确保 `<...>` 仅限标准人声动作标签（如 `<sigh>`, `<laugh>`, `<chuckle>`, `<gasp>`, `<breath>`, `<short pause>`, `<long pause>`, `<sob>`, `<whispers>`），不得出现中文标签或环境音效标签。
4. **`style` 与 `emotion_intensity` 合规（适配 Drama 3）**：确保 `style` 为简短英文语气/起伏描述（2~6词）或空串；有情绪起伏的对话和带代入感的旁白应保留 `1` 及对应 `style`，仅把真正平淡客观的叙述设为 `0` 并清空 `style`，勿对日常句滥用 `2`。
5. **绝对禁止删减台词或改动原意**。

输入是什么结构，修正后请原样返回相同结构的 JSON：
{
  "lines": [ ... ]
}"""


def build_pass_b2_user(cast_names: list[str], lines: list[dict[str, Any]]) -> str:
    return (
        f"合法说话人列表：{json.dumps(['旁白', *cast_names], ensure_ascii=False)}\n\n"
        f"待审校剧本：\n{json.dumps({'lines': lines}, ensure_ascii=False)}\n\n"
        "请输出审校后的 JSON："
    )
