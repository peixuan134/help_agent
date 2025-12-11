# 导入必要的库
import os
import gradio as gr  # 用于创建Web界面
import requests      # 用于发送HTTP请求到API
import json          # 用于处理JSON数据
import pymysql       # 用于连接MySQL数据库
from dotenv import load_dotenv
from pymysql.cursors import DictCursor
from pymysql.err import IntegrityError
import bcrypt

# 常量定义
MAX_REASONS = 20  # 最大理由数，用于限制评分滑块的数量

load_dotenv()
# API配置信息
API_URL = "https://api.siliconflow.cn/v1/chat/completions"  # DeepSeek API接口地址
API_KEY = os.getenv("API_KEY")
# password = os.getenv("PASSWORD")
# 数据库配置信息
# DB_CONFIG = {
#     "host": "localhost",
#     "user": "root",
#     "password": password,
#     "database": "help_agent",
#     "port": 3306,
#     "charset": "utf8mb4",
#     "cursorclass": DictCursor,
#     "autocommit": True
# }

DB_CONFIG = {
    "host": os.getenv("DB_HOST"),
    "user": os.getenv("DB_USER"),
    "password": os.getenv("DB_PASS"),
    "database": os.getenv("DB_NAME","help_agent"),
    "port": int(os.getenv("DB_PORT","3306")),
    "charset": "utf8mb4",
    "cursorclass": DictCursor,
    "autocommit": True
}

def slider_visibility_updates(show: bool):
    """
    根据布尔值批量生成滑块显隐更新列表
    """
    return [gr.update(visible=show) for _ in range(MAX_REASONS)]


def safe_fmt_time(value):
    from datetime import datetime
    if isinstance(value, datetime):
        return value.strftime("%Y-%m-%d %H:%M")
    return str(value or "")


def safe_json(text, default):
    if not text:
        return default
    try:
        return json.loads(text)
    except Exception:
        return default


def format_history_table(rows):
    """格式化历史记录表格，为每条记录添加用户内部序号"""
    result = []
    for idx, row in enumerate(rows, start=1):  # ✅ 从1开始计数
        result.append([
            f"{idx:02d}",  # ✅ 格式化为 01, 02, 03...
            row.get("problem") or "（未填写主题）",
            row.get("status") or "-",
            safe_fmt_time(row.get("created_at")),
        ])
    return result


def build_history_detail(conv, messages, user_rank=None):
    """构建历史记录详情页面，显示用户内部序号而非数据库ID"""
    if not conv:
        return "暂无可展示的会话详情。"

    options = safe_json(conv.get("options_json"), [])
    option_details = safe_json(conv.get("option_details_json"), {})  # ✅ 新增
    benefits = safe_json(conv.get("benefits_json"), {})
    costs = safe_json(conv.get("costs_json"), {})
    scores = safe_json(conv.get("final_scores_json"), {})

    lines = [
        f"### 会话 #{user_rank or f'{conv['id']:02d}'}",  # ✅ 显示用户内部序号,
        f"- **主题**：{conv.get('problem') or '（未填写）'}",
        f"- **状态**：{conv.get('status') or '-'}",
        f"- **创建时间**：{safe_fmt_time(conv.get('created_at'))}",
        "",
        "#### 选项说明",  # ✅ 新增部分
    ]
    
    # ✅ 显示每个选项的具体描述
    if options:
        for opt in options:
            detail = option_details.get(opt, "（未描述）")
            lines.append(f"- **选项 {opt}**：{detail}")
    else:
        lines.append("- 暂无选项记录")
    
    lines.extend([
        "",
        "#### 最终得分",
    ])

    if scores:
        for opt, sc in scores.items():
            detail = option_details.get(opt, "")
            lines.append(f"- {opt}（{detail}）: {sc} 分")
    else:
        lines.append("- 暂无评分结果")

    lines.append("")
    lines.append("#### 收益 / 成本摘要")
    option_keys = options or list(benefits.keys())
    if not option_keys:
        lines.append("- 暂无收益/成本记录")
    else:
        for opt in option_keys:
            b_list = benefits.get(opt, [])
            c_list = costs.get(opt, [])
            lines.append(f"- **{opt} 收益**：{'; '.join(b_list) if b_list else '暂无'}")
            lines.append(f"- **{opt} 成本**：{'; '.join(c_list) if c_list else '暂无'}")

    lines.append("")
    lines.append("#### 对话记录")
    if not messages:
        lines.append("暂无消息记录")
    else:
        for msg in messages:
            who = "用户" if msg["role"] == "user" else "助手"
            ts = safe_fmt_time(msg.get("created_at"))
            lines.append(f"- **{who} {ts}**：{msg.get('content') or ''}")

    if conv.get("summary"):
        lines.append("")
        lines.append("#### AI 总结")
        lines.append(conv["summary"])

    return "\n".join(lines)



# ------------------ 数据库工具方法 ------------------
def get_db_connection():
    """
    获取数据库连接
    """
    return pymysql.connect(**DB_CONFIG)

def create_conversation_record(user_id=None):
    """
    创建会话记录并返回会话ID
    """
    try:
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO conversations (user_id, status)
                VALUES (%s, 'ongoing')
                """,
                (user_id,)
            )
            conversation_id = cursor.lastrowid
            return conversation_id
    except Exception as exc:
        print(f"[DB] 创建会话记录失败: {exc}")
        return None
    finally:
        try:
            conn.close()
        except Exception:
            pass


def save_message(conversation_id, role, content, step_label):
    """
    保存对话消息记录
    """
    if not conversation_id:
        return
    try:
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO conversation_messages (conversation_id, role, step_label, content)
                VALUES (%s, %s, %s, %s)
                """,
                (conversation_id, role, str(step_label), content)
            )
    except Exception as exc:
        print(f"[DB] 保存消息失败: {exc}")
    finally:
        try:
            conn.close()
        except Exception:
            pass


def update_conversation_snapshot(memory, status_override=None):
    """
    将当前内存状态更新到会话快照中，便于后续查询/打印
    """
    conversation_id = memory.get("conversation_id")
    if not conversation_id:
        return

    snapshot = {
        "problem": memory.get("problem"),
        "options_json": json.dumps(memory.get("options", []), ensure_ascii=False),
        "option_details_json": json.dumps(memory.get("option_details", {}), ensure_ascii=False),  # ✅ 新增
        "benefits_json": json.dumps(memory.get("benefits", {}), ensure_ascii=False),
        "costs_json": json.dumps(memory.get("costs", {}), ensure_ascii=False),
        "meaning": memory.get("meaning"),
        "values_reflection": memory.get("values"),
        "final_choice": memory.get("final_choice"),
        "final_scores_json": json.dumps(memory.get("final_scores", {}), ensure_ascii=False),
        "summary": memory.get("summary", "")
    }

    try:
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                UPDATE conversations
                SET problem=%s,
                    options_json=%s,
                    option_details_json=%s,
                    benefits_json=%s,
                    costs_json=%s,
                    meaning=%s,
                    values_reflection=%s,
                    final_choice=%s,
                    final_scores_json=%s,
                    summary=%s,
                    status=COALESCE(%s, status),
                    updated_at=NOW()
                WHERE id=%s
                """,
                (
                    snapshot["problem"],
                    snapshot["options_json"],
                    snapshot["option_details_json"],  # ✅ 新增参数
                    snapshot["benefits_json"],
                    snapshot["costs_json"],
                    snapshot["meaning"],
                    snapshot["values_reflection"],
                    snapshot["final_choice"],
                    snapshot["final_scores_json"],
                    snapshot["summary"],
                    status_override,
                    conversation_id
                )
            )
    except Exception as exc:
        print(f"[DB] 更新会话快照失败: {exc}")
    finally:
        try:
            conn.close()
        except Exception:
            pass


def ensure_conversation(memory):
    """
    确保当前决策流程绑定了数据库中的会话记录
    """
    if memory.get("conversation_id"):
        return memory["conversation_id"]
    conversation_id = create_conversation_record(memory.get("user_id"))
    memory["conversation_id"] = conversation_id
    return conversation_id

def fetch_user_conversations(user_id, limit=100):
    if not user_id:
        return []
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT id, problem, status, created_at
                FROM conversations
                WHERE user_id=%s
                ORDER BY created_at DESC
                LIMIT %s
                """,
                (user_id, limit),
            )
            return cursor.fetchall() or []
    finally:
        conn.close()


def fetch_conversation_messages(conversation_id):
    if not conversation_id:
        return []
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                """
                SELECT role, content, created_at
                FROM conversation_messages
                WHERE conversation_id=%s
                ORDER BY id
                """,
                (conversation_id,),
            )
            return cursor.fetchall() or []
    finally:
        conn.close()


def load_conversation_snapshot(conversation_id):
    if not conversation_id:
        return None
    conn = get_db_connection()
    try:
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT * FROM conversations WHERE id=%s LIMIT 1",
                (conversation_id,),
            )
            return cursor.fetchone()
    finally:
        conn.close()


def delete_conversation(conversation_id, user_id):
    """
    删除指定的会话记录（需要验证用户权限）
    
    参数:
        conversation_id: 要删除的会话ID
        user_id: 当前用户ID（用于权限验证）
    
    返回:
        tuple: (成功与否, 消息)
    """
    if not conversation_id or not user_id:
        return False, "参数错误"
    
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cursor:
            # 先验证该会话属于当前用户
            cursor.execute(
                "SELECT user_id FROM conversations WHERE id=%s LIMIT 1",
                (conversation_id,),
            )
            result = cursor.fetchone()
            if not result:
                return False, "会话不存在"
            
            if result.get("user_id") != user_id:
                return False, "您无权删除此会话"
            
            # 删除关联的消息记录
            cursor.execute(
                "DELETE FROM conversation_messages WHERE conversation_id=%s",
                (conversation_id,),
            )
            
            # 删除会话记录
            cursor.execute(
                "DELETE FROM conversations WHERE id=%s",
                (conversation_id,),
            )
            
            return True, "删除成功"
    except Exception as exc:
        print(f"[DB] 删除会话失败: {exc}")
        return False, f"删除失败：{exc}"
    finally:
        if conn:
            try:
                conn.close()
            except Exception:
                pass

# ------------------ 用户管理工具函数 ------------------
def hash_password(plain: str) -> str:
    return bcrypt.hashpw(plain.encode("utf-8"), bcrypt.gensalt()).decode("utf-8")


def check_password(plain: str, hashed: str) -> bool:
    try:
        return bcrypt.checkpw(plain.encode("utf-8"), hashed.encode("utf-8"))
    except Exception:
        return False


def get_user_by_username(username: str):
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                "SELECT id, username, password_hash, display_name, email, is_active FROM users WHERE username=%s LIMIT 1",
                (username,),
            )
            return cursor.fetchone()
    except Exception as exc:
        print(f"[DB] 获取用户失败: {exc}")
        return None
    finally:
        if conn:
            conn.close()


def create_user(username: str, password: str, display_name: str = "", email: str = ""):
    conn = None
    try:
        conn = get_db_connection()
        with conn.cursor() as cursor:
            cursor.execute(
                """
                INSERT INTO users (username, password_hash, display_name, email)
                VALUES (%s, %s, %s, %s)
                """,
                (username, hash_password(password), display_name or None, email or None),
            )
            return cursor.lastrowid
    except IntegrityError:
        raise ValueError("用户名或邮箱已存在")
    except Exception as exc:
        print(f"[DB] 创建用户失败: {exc}")
        raise
    finally:
        if conn:
            conn.close()


def authenticate_user(username: str, password: str):
    user = get_user_by_username(username)
    if not user or not user.get("is_active"):
        return None
    if check_password(password, user["password_hash"]):
        return user
    return None

# ------------------ DeepSeek 调用 ------------------


def deepseek_chat(
    messages,
    model="deepseek-ai/DeepSeek-R1-0528-Qwen3-8B",
    *,
    temperature=0.7,
    max_tokens=2048,
    timeout=200,  # ✅ 修改为 200 秒
    retries=2,
    system_prompt="你是一个温和的大学生心理辅导助手，回答要简洁、富有同理心。"
):
    """
    更鲁棒的 DeepSeek Chat 封装。
    - 支持字符串或消息列表作为输入
    - 自动追加 system prompt
    - 失败自动重试，并返回可读错误
    """
    if isinstance(messages, str):
        messages = [{"role": "user", "content": messages}]
    elif isinstance(messages, list):
        normalized = []
        for msg in messages:
            if isinstance(msg, dict) and {"role", "content"} <= msg.keys():
                normalized.append({"role": msg["role"], "content": msg["content"]})
        messages = normalized or [{"role": "user", "content": str(messages)}]
    else:
        messages = [{"role": "user", "content": str(messages)}]

    if system_prompt:
        if messages and messages[0].get("role") == "system":
            messages[0]["content"] = system_prompt + "\n\n" + messages[0]["content"]
        else:
            messages.insert(0, {"role": "system", "content": system_prompt})

    payload = {
        "model": model,
        "messages": messages,
        "temperature": temperature,
        "max_tokens": max_tokens,
    }
    headers = {"Authorization": f"Bearer {API_KEY}", "Content-Type": "application/json"}

    last_error = "未知错误"
    for attempt in range(retries + 1):
        try:
            resp = requests.post(API_URL, headers=headers, json=payload, timeout=timeout)
            resp.raise_for_status()
            data = resp.json()
            if data.get("choices"):
                return data["choices"][0]["message"]["content"]
            return json.dumps(data, ensure_ascii=False)
        except requests.Timeout:
            last_error = "请求超时"
        except requests.HTTPError as exc:
            error_text = resp.text[:500] if "resp" in locals() else str(exc)
            last_error = f"HTTP错误: {exc} - {error_text}"
        except Exception as exc:
            last_error = f"调用异常: {exc}"

    return f"调用 DeepSeek 失败，请稍后重试。原因：{last_error}"


# ------------------ 决策流程 ------------------
# 定义决策流程的各个步骤，用于引导用户完成决策过程
STEPS = {
    1: "第一步：最近我需要做选择的一件事情是？",  # 问题定义阶段
    2: "第二步：我面临的选择有哪些？请告诉我具体有多少个选项，并命名（如A/B/C）",  # 选项确定阶段
    3: ("第三步（收益列举）：请在「收益和成本列举」模块中，逐条独立输入**选择 {opt}** 的每一项收益（每一条都是明确的收益点）。\n"
        "你可以依自身情况暂停书写；输入「完成」即可结束本轮收益列举。"),  # 收益分析阶段
    4: ("第三步（成本列举）：现在请继续在同一模块中，逐条独立输入**选择 {opt}** 的每项成本/损失（如时间、金钱、精力、机会成本等）\n。"
        "输入「完成」即可结束本轮成本列举，系统会即时记录并在滑块评分阶段呈现。"),  # 成本分析阶段
    5: "第四步：请使用滑块对每条理由评分（1-10）",  # 评分阶段
    6: ("如果你已经做出了清晰的选择，可以停在这里。如果你依然不确定自己的选择，想要探索选择背后的价值观，可以继续完成后面的书写。\n"
        "第五步：请思考：\n"
        "1. 这个选择意味着我在意什么或者它体现了我想成为一个什么样的人？？\n"
        # "2. 基于此，我接下来准备采取什么行动？\n"
        ),  # 意义思考阶段
    6.1: ("第六步："
          "分析每个选择背后代表的价值观，看看自己更认可哪一种：\n"
          "选择 A 意味着：\n"
          "选择 B 意味着："),  # 价值观澄清阶段
    7: "第七步：完成价值观澄清后，你更倾向的选择是什么？"  # 最终决策阶段
}

def init_memory():
    """
    初始化内存状态，用于存储用户决策过程中的所有信息

    返回:
        dict: 包含所有需要跟踪的决策状态信息的字典
    """
    return {
        "problem": "",            # 用户的决策问题
        "options": [],            # 用户面临的选择选项（如A、B、C）
        "option_details": {},     # ✅ 新增：存储每个选项的具体描述（如{"A": "考研", "B": "工作"}）
        "benefits": {},           # 每个选项的收益列表（逐条存储）
        "costs": {},              # 每个选项的成本列表（逐条存储）
        "reasons": {},            # 所有理由的详细信息，key -> {type, opt, text, score}
        "reasons_order": [],      # 理由的顺序列表，用于显示
        "final_scores": {},       # 每个选项的最终得分
        "meaning": "",           # 用户对选择意义的思考
        "values": "",            # 用户的价值观思考
        "final_choice": "",      # 用户的最终选择
        "summary": "",           # AI生成的最终总结
        "conversation_id": None, # 对应数据库中的会话ID
        "user_id": None,         # 预留：当前登录用户ID
        "_step": 1,               # 当前决策步骤
        "_opt": 0                 # 当前处理的选项索引
    }


def build_reason_summary(memory):
    """
    根据当前记忆状态整理所有收益与成本，生成评分提示文本并刷新理由顺序。
    """
    memory["reasons"] = {}
    memory["reasons_order"] = []
    reason_id = 1
    summary_text = "下面是你列出的所有理由，请逐条打分（1-10）：\n\n"

    for opt in memory["options"]:
        summary_text += f"## 选择 {opt}\n### 收益:\n"
        benefit_items = memory["benefits"][opt]
        if isinstance(benefit_items, str):
            benefit_items = [x.strip() for x in benefit_items.split("\n") if x.strip()]
        for b in benefit_items:
            key = f"{opt}_benefit_{reason_id}"
            memory["reasons"][key] = {"type": "benefit", "opt": opt, "text": b, "score": 5}  # ✅ 初始化 score=5
            memory["reasons_order"].append({"key": key, "type": "benefit", "opt": opt, "text": b})
            summary_text += f"- ({key}) {b}\n"
            reason_id += 1

        summary_text += "### 成本:\n"
        cost_items = memory["costs"][opt]
        if isinstance(cost_items, str):
            cost_items = [x.strip() for x in cost_items.split("\n") if x.strip()]
        for c in cost_items:
            key = f"{opt}_cost_{reason_id}"
            memory["reasons"][key] = {"type": "cost", "opt": opt, "text": c, "score": 5}  # ✅ 初始化 score=5
            memory["reasons_order"].append({"key": key, "type": "cost", "opt": opt, "text": c})
            summary_text += f"- ({key}) {c}\n"
            reason_id += 1

        summary_text += "\n"

    return summary_text

# ------------------ 核心处理逻辑 ------------------
def process_step(user_input, history, step_state, opt_state, memory):
    """
    处理决策流程的核心函数，根据当前步骤和用户输入推进决策过程

    参数:
        user_input (str): 用户的输入文本
        history (list): 对话历史记录
        step_state (int/float): 当前所在的决策步骤
        opt_state (int): 当前处理的选项索引
        memory (dict): 存储所有决策状态的字典

    返回:
        tuple: (更新后的对话历史, 下一步状态, 下一步选项索引, 更新后的内存)
    """
    # 确保对话历史不为空
    if history is None:
        history = []

    # 确保数据库会话已创建
    conversation_id = ensure_conversation(memory)

    # 添加用户输入到对话历史
    history.append({"role": "user", "content": user_input})
    save_message(conversation_id, "user", user_input, step_state)

    # Step 1: 获取用户需要决策的问题
    if step_state == 1:
        memory["problem"] = user_input  # 保存用户的决策问题
        reply = STEPS[2]  # 引导用户进入下一步
        next_step_state = 2  # 设置下一步状态
        next_opt_state = 0  # 重置选项索引

    # Step 2: 获取用户面临的选择选项
    elif step_state == 2:
        # 从用户输入中提取选项（单个字母），如A、B、C等
        opts = [s.upper() for s in user_input.replace(",", " ").split() if len(s)==1 and s.isalpha()]
        # 如果没有提取到有效选项，默认使用A和B两个选项
        if not opts:
            opts = ["A", "B"]
        # 保存选项并初始化相关数据结构
        memory["options"] = opts
        memory["option_details"] = {}  # ✅ 初始化选项描述存储
        for o in opts:
            memory["benefits"][o] = []
            memory["costs"][o] = []
        # ✅ 进入 Step 2.1: 捕获选项描述
        reply = f"感谢您列出选项 {' 和 '.join(opts)}。\n\n现在，请逐一描述每个选项具体是什么。\n\n请告诉我，**选项 {opts[0]}** 具体是什么？"
        next_step_state = 2.1  # ✅ 新步骤
        next_opt_state = 0
    
    # ✅ Step 2.1: 捕获选项描述（新增）
    elif step_state == 2.1:
        # 获取当前正在描述的选项
        opts = memory["options"]
        current_opt_idx = opt_state  # 使用 opt_state 跟踪当前选项索引
        
        if current_opt_idx < len(opts):
            # 保存当前选项的描述
            current_opt = opts[current_opt_idx]
            user_text = user_input.strip()
            if user_text:
                memory["option_details"][current_opt] = user_text
            
            # 检查是否还有更多选项需要描述
            next_opt_idx = current_opt_idx + 1
            if next_opt_idx < len(opts):
                # 继续描述下一个选项
                reply = f"已记录：**选项 {current_opt}** = {user_text}\n\n现在请描述 **选项 {opts[next_opt_idx]}**："
                next_step_state = 2.1
                next_opt_state = next_opt_idx
            else:
                # 所有选项描述完成，进入 Step 3 分析收益
                reply = STEPS[3].format(opt=opts[0])
                next_step_state = 3
                next_opt_state = 0
        else:
            # 异常情况
            reply = STEPS[3].format(opt=memory["options"][0])
            next_step_state = 3
            next_opt_state = 0

    # Step 3: 获取选项的收益
    elif step_state == 3:
        opt = memory["options"][opt_state]  # 获取当前选项
        user_text = user_input.strip()
        done_signals = {"完成", "结束", "结束", "下一步"}
        done_signals_lower = {"done", "ok"}
        if user_text in done_signals or user_text.lower() in done_signals_lower:
            if memory["benefits"][opt]:
                # 引导用户分析该选项的成本
                reply = STEPS[4].format(opt=opt)
                next_step_state = 4
            else:
                reply = ("尚未记录任何收益喔！前线输入至少一条收益，再输入「完成」进入成分分析。")
                next_step_state = 3
            next_opt_state = opt_state
        else:
            entries = []
            for line in user_input.split("\n"):
                cleaned = line.strip().lstrip("·•-—*0123456789.、，)(（） 　")
                cleaned = cleaned.strip()
                if cleaned:
                    entries.append(cleaned)
            if not entries:
                reply = ("暂未捕捉到有效的收益內容，请聚焦于选择**"
                         f"{opt} **的单一选择描述，或输入**「完成」**结束列举。")
            else:
                memory["benefits"][opt].extend(entries)
                preview_lines = "\n".join(
                    f"{idx+1}. {text}" for idx, text in enumerate(memory["benefits"][opt])
                )
                reply = (f"✅ 已未选择 {opt} 记录以下收益：\n{preview_lines}\n\n"
                         "若仍有新的收益，可持续逐步输入；若暂时告一段落，请输入「完成」以完成成本分析。")
            next_step_state = 3
            next_opt_state = opt_state

    # Step 4: 获取选项的成本
    elif step_state == 4:
        opt = memory["options"][opt_state]  # 获取当前选项
        user_text = user_input.strip()
        done_signals = {"完成", "结束", "结束", "下一步"}
        done_signals_lower = {"done", "ok"}
        if user_text in done_signals or user_text.lower() in done_signals_lower:
            if memory["costs"][opt]:
                if opt_state + 1 < len(memory["options"]):
                    next_opt = memory["options"][opt_state+1]
                    reply = STEPS[3].format(opt=next_opt)
                    next_step_state = 3
                    next_opt_state = opt_state + 1  # 移动到下一个选项
                else:
                    reply = build_reason_summary(memory)
                    next_step_state = 5  # 进入评分阶段
                    next_opt_state = 0
            else:
                reply = ("尚未记录任何成本喔！请先输入至少一条具体成本，再输入「完成」进入下一阶段。")
                next_step_state = 4
                next_opt_state = opt_state
        else:
            entries = []
            for line in user_input.split("\n"):
                cleaned = line.strip().lstrip("·•-—*0123456789.、，)(（） 　")
                cleaned = cleaned.strip()
                if cleaned:
                    entries.append(cleaned)
            if not entries:
                reply = (f"暂未捕捉到有效的成本内容，请聚焦于选择 {opt} 的单一成本/损失描述，"
                         "或输入「完成」进入下一阶段。")
            else:
                memory["costs"][opt].extend(entries)
                preview_lines = "\n".join(
                    f"{idx+1}. {text}" for idx, text in enumerate(memory["costs"][opt])
                )
                reply = (f" 已为选择 {opt} 记录以下成本/损失：\n{preview_lines}\n\n"
                         "若仍有新的成本，可继续逐条输入；若暂时告一段落，请输入「完成」进入下一阶段。")
            next_step_state = 4
            next_opt_state = opt_state
    # Step 5: 准备评分界面
    elif step_state == 5:
        reply = "请使用下方滑块为每条理由打分，然后点击提交评分。"
        next_step_state = 5
        next_opt_state = 0

    # Step 6: 获取用户对选择意义的思考
    elif step_state == 6:
        memory["meaning"] = user_input
        reply = STEPS[6.1]  # 进入价值观澄清阶段
        next_step_state = 6.1
        next_opt_state = 0

    # Step 6.1: 获取用户的价值观思考
    elif step_state == 6.1:
        memory["values"] = user_input  # 保存价值观思考
        reply = STEPS[7]  # 进入最终选择阶段
        next_step_state = 7
        next_opt_state = 0

    # Step 7: 获取用户的最终选择
    elif step_state == 7:
        memory["final_choice"] = user_input
        reply = "流程完成！请生成最终总结..."
        next_step_state = 8  # 准备生成总结
        next_opt_state = 0

    # Step 8: 生成决策总结
    elif step_state == 8:
        # 用户输入可作为触发生成总结的指令
        # 构建提示，请求AI生成总结
        # ✅ 构建包含选项描述的选项信息
        options_info = ""
        if memory["options"]:
            for opt in memory["options"]:
                detail = memory["option_details"].get(opt, "")
                if detail:
                    options_info += f"选项 {opt}：{detail}\n"
        
        prompt = f"""
                请根据用户决策过程生成总结：
                
                选择主题: {memory['problem']}
                {options_info if options_info else f"选项: {memory['options']}"}
                收益: {memory['benefits']}
                成本: {memory['costs']}
                理由评分: {memory['reasons']}
                意义: {memory['meaning']}
                价值观: {memory['values']}
                最终选择: {memory['final_choice']}
                
                请生成四部分内容：
                1. 核心选择
                2. 关键对比
                3. 用户重视的价值观
                4. 行动建议（80字以内）
                """

        # 调用DeepSeek API生成总结
        summary = deepseek_chat(prompt)
        memory["summary"] = summary
        reply = summary
        next_step_state = 9  # 流程结束
        next_opt_state = 0

    # 流程结束
    else:
        reply = "流程已完成。如需重新开始，请刷新页面。"
        next_step_state = 9
        next_opt_state = 0

    # 添加助手回复到对话历史
    history.append({"role":"assistant","content":reply})
    save_message(conversation_id, "assistant", reply, next_step_state)

    # 更新内存中的步骤和选项状态
    memory["_step"] = next_step_state
    memory["_opt"] = next_opt_state
    status_flag = "completed" if isinstance(next_step_state, (int, float)) and next_step_state >= 9 else None
    update_conversation_snapshot(memory, status_flag)

    # 返回更新后的所有状态
    return history, next_step_state, next_opt_state, memory

# ------------------ Gradio UI ------------------
# 创建Gradio界面
with gr.Blocks(title="DeepSeek 决策助手") as demo:
    # 页面标题
    gr.Markdown("## 🤖 DeepSeek 决策助手")

    # 状态存储器
    auth_state = gr.State({"user_id": None, "username": None})
    mem_state = gr.State(init_memory())  # 决策流程状态

    # 登录 / 注册区
    with gr.Column(visible=True) as login_area:
        gr.Markdown("### 👤 用户登录 / 注册")
        with gr.Row():
            login_username = gr.Textbox(label="用户名", placeholder="请输入用户名")
            login_password = gr.Textbox(label="密码", placeholder="请输入密码", type="password")
        login_btn = gr.Button("登录", variant="primary")
        login_status = gr.Markdown("请先登录后再与决策助手互动。")

        with gr.Accordion("还没有账号？点击展开注册", open=False):
            reg_username = gr.Textbox(label="用户名", placeholder="支持字母、数字组合")
            reg_password = gr.Textbox(label="密码", type="password", placeholder="至少 6 位")
            reg_confirm = gr.Textbox(label="确认密码", type="password", placeholder="再次输入密码")
            reg_display = gr.Textbox(label="昵称（可选）", placeholder="用于展示的称呼")
            reg_email = gr.Textbox(label="邮箱（可选）", placeholder="example@email.com")
            register_btn = gr.Button("注册", variant="secondary")
            register_status = gr.Markdown("")

    # 决策助手主体区（登录后可见）
    with gr.Column(visible=False) as chat_area:
        logout_btn = gr.Button("退出登录", variant="secondary", visible=False)
        
        # 使用标签页分离"历史记录"和"新建对话"
        with gr.Tabs() as main_tabs:
            # 标签页1：新建对话
            with gr.Tab("💬 新建对话", id="chat_tab"):
                chat = gr.Chatbot(type="messages", height=500)  # 对话显示区域
                inp = gr.Textbox(label="请输入内容并回车", interactive=True)  # 用户输入框，登录后可交互

                # Slider 区：用于评分的滑块组
                with gr.Column(visible=False) as slider_area:  # 初始隐藏
                    slider_title = gr.Markdown("### 评分区：请为每条理由打分（1-10）")  # 评分区标题
                    sliders = []  # 存储滑块组件的列表
                    # 创建最多MAX_REASONS个滑块，初始都隐藏
                    for i in range(MAX_REASONS):
                        sliders.append(gr.Slider(minimum=1, maximum=10, step=1, value=5, label=f"理由 {i+1}", visible=False))
                    # 评分提交按钮，初始隐藏
                    submit_btn = gr.Button("提交评分", visible=False)
            # 标签页2：历史对话记录
            with gr.Tab("📚 历史对话记录", id="history_tab"):
                with gr.Row():
                    with gr.Column(scale=1):
                        history_refresh_btn = gr.Button("🔄 刷新列表", variant="primary")
                        history_table = gr.Dataframe(
                            headers=["ID", "主题", "状态", "创建时间"],
                            interactive=False,
                            label="我的对话记录",
                            type="array"
                        )
                        history_select_dropdown = gr.Dropdown(
                            choices=[],
                            label="选择要查看的对话",
                            interactive=True
                        )
                        with gr.Row():
                            history_view_btn = gr.Button("查看详情", variant="secondary")
                            history_delete_btn = gr.Button("🗑️ 删除记录", variant="stop")  # ✅ 新增删除按钮
                        history_delete_status = gr.Markdown("")  # ✅ 删除状态提示
                    with gr.Column(scale=2):
                        history_detail = gr.Markdown("### 请从左侧选择一条对话记录查看详情")
            
    # 输入回调函数：处理用户输入并更新界面
    def on_submit_chat(text, chat_hist, mem):
        """
        处理用户提交的文本输入
        """
        hist, next_step, next_opt, new_mem = process_step(text, chat_hist, mem["_step"], mem["_opt"], mem)
        slider_updates = []
        show_area = False
        if new_mem["_step"] == 5 and len(new_mem["reasons_order"]) > 0:
            show_area = True
            for i in range(MAX_REASONS):
                if i < len(new_mem["reasons_order"]):
                    reason = new_mem["reasons_order"][i]
                    slider_updates.append(
                        gr.update(
                            visible=True,
                            label=f"{reason['key']} ({reason['opt']} {reason['type']}) {reason['text']}",
                            value=5,
                        )
                    )
                else:
                    slider_updates.append(gr.update(visible=False))
        else:
            slider_updates = slider_visibility_updates(False)
        return hist, new_mem, gr.update(value=""), gr.update(visible=show_area), *slider_updates, gr.update(visible=show_area)

    inp.submit(
        on_submit_chat,
        inputs=[inp, chat, mem_state],
        outputs=[chat, mem_state, inp, slider_area, *sliders, submit_btn],
    )

    # 评分提交函数：处理用户的评分并计算结果
    def on_submit_scores(chat_hist, mem, *vals):
        """
        处理用户提交的评分，计算各选项总分并更新界面
        """
        slider_payload = {}
        # 保存每条理由的评分
        for i, r in enumerate(mem["reasons_order"]):
            if i < len(vals):
                score_val = int(vals[i])
                mem["reasons"][r["key"]]["score"] = score_val
                slider_payload[r["key"]] = score_val

        # 计算每个选项的总分
        mem["final_scores"] = {}
        for opt in mem["options"]:
            benefit_sum = sum(r.get("score", 5) for r in mem["reasons"].values() if r["opt"] == opt and r["type"] == "benefit")  # ✅ 使用 .get() 防止 KeyError
            cost_sum = sum(r.get("score", 5) for r in mem["reasons"].values() if r["opt"] == opt and r["type"] == "cost")      # ✅ 使用 .get() 防止 KeyError
            mem["final_scores"][opt] = benefit_sum - cost_sum

        # 构建总分展示文本
        out = "### 每个选择总分:\n"
        for opt, sc in mem["final_scores"].items():
            out += f"- {opt}: {sc} 分\n"
        out += "\n" + STEPS[6]

        # 更新对话历史
        chat_hist.append({"role": "assistant", "content": out})
        conv_id = mem.get("conversation_id")
        if slider_payload:
            save_message(conv_id, "user", f"评分提交：{json.dumps(slider_payload, ensure_ascii=False)}", "5_scores")
        save_message(conv_id, "assistant", out, 6)

        # 隐藏评分相关组件
        for slider in sliders:
            slider.visible = False
        submit_btn.visible = False

        # 更新步骤状态
        mem["_step"] = 6
        update_conversation_snapshot(mem)

        return chat_hist, mem, slider_area, submit_btn

    submit_btn.click(
        on_submit_scores,
        inputs=[chat, mem_state] + sliders,
        outputs=[chat, mem_state, slider_area, submit_btn],
    )

    # 页面初始化函数：设置初始欢迎信息和状态
    def start():
        """
        初始化应用，设置欢迎信息和初始状态
        """
        opening = {"role": "assistant", "content": "你好！我是决策助手小Q。\n\n" + STEPS[1]}
        return [opening], init_memory()

    def handle_login(username, password, auth, mem, chat_hist):
        slider_updates = slider_visibility_updates(False)
        current_visible = bool(auth and auth.get("user_id"))
        base_history = chat_hist if chat_hist else start()[0]
        base_mem = mem if mem else init_memory()

        login_visible = gr.update(visible=not current_visible)  # ✅ 修复：登录未成功时显示登录区
        hide_login = gr.update(visible=False)

        if not username or not password:
            return (
                "请输入完整的用户名与密码。",         # login_status
                auth,                               # auth_state
                base_history,                       # chat
                base_mem,                           # mem_state
                gr.update(visible=True),            # login_area (保持显示)
                gr.update(visible=False),           # chat_area (隐藏)
                gr.update(visible=False),           # slider_area (隐藏)
                *slider_updates,                    # sliders
                gr.update(visible=False),           # submit_btn (隐藏)
                gr.update(value="", interactive=False),  # inp (不可交互)
                gr.update(visible=False),           # logout_btn (隐藏)
            )

        user = authenticate_user(username.strip(), password.strip())
        if not user:
            return (
                "登录失败：用户名或密码不正确。",     # login_status
                auth,                               # auth_state
                base_history,                       # chat
                base_mem,                           # mem_state
                gr.update(visible=True),            # login_area (保持显示)
                gr.update(visible=False),           # chat_area (隐藏)
                gr.update(visible=False),           # slider_area (隐藏)
                *slider_updates,                    # sliders
                gr.update(visible=False),           # submit_btn (隐藏)
                gr.update(value="", interactive=False),  # inp (不可交互)
                gr.update(visible=False),           # logout_btn (隐藏)
            )

        history, fresh_mem = start()
        fresh_mem["user_id"] = user["id"]
        message = f"登录成功，欢迎 {user.get('display_name') or user['username']}！"
        return (
            message,                                           # login_status
            {"user_id": user["id"], "username": user["username"]},  # auth_state
            history,                                           # chat
            fresh_mem,                                         # mem_state
            gr.update(visible=False),                         # login_area (隐藏登录区)
            gr.update(visible=True),                          # chat_area (显示聊天区)
            gr.update(visible=False),                         # slider_area (隐藏滑块)
            *slider_updates,                                  # sliders
            gr.update(visible=False),                         # submit_btn (隐藏评分按钮)
            gr.update(value="", interactive=True),            # inp (输入框可交互)
            gr.update(visible=True),                          # logout_btn (显示退出按钮)
        )

    def handle_logout(auth, mem, chat_hist):
        slider_updates = slider_visibility_updates(False)
        history, fresh_mem = start()
        return (
            "已退出登录，期待你下次再来 👋",
            {"user_id": None, "username": None},
            history,
            fresh_mem,
            gr.update(visible=True),
            gr.update(visible=False),
            gr.update(visible=False),
            *slider_updates,
            gr.update(visible=False),
            gr.update(value="", interactive=False),
            gr.update(visible=False),
            gr.update(visible=False),
        )

    def handle_register(username, password, confirm, display_name, email):
        username = (username or "").strip()
        password = (password or "").strip()
        confirm = (confirm or "").strip()
        display_name = (display_name or "").strip()
        email = (email or "").strip()

        if not username or not password or not confirm:
            return "请完整填写用户名与密码。"
        if len(username) < 3:
            return "用户名长度至少为 3 个字符。"
        if len(password) < 6:
            return "密码长度至少为 6 个字符。"
        if password != confirm:
            return "两次输入的密码不一致。"

        try:
            create_user(username, password, display_name, email)
            return "注册成功！请返回上方使用该账号登录。"
        except ValueError as ve:
            return f"注册失败：{ve}"
        except Exception:
            return "注册失败：请稍后重试或联系管理员。"

    # 事件绑定
    login_btn.click(
        handle_login,
        inputs=[login_username, login_password, auth_state, mem_state, chat],
        outputs=[
            login_status,
            auth_state,
            chat,
            mem_state,
            login_area,
            chat_area,
            slider_area,
            *sliders,
            submit_btn,
            inp,
            logout_btn,
        ],
    )

    logout_btn.click(
        handle_logout,
        inputs=[auth_state, mem_state, chat],
        outputs=[
            login_status,
            auth_state,
            chat,
            mem_state,
            login_area,
            chat_area,
            slider_area,
            *sliders,
            submit_btn,
            inp,
            logout_btn,
        ],
    )

    register_btn.click(
        handle_register,
        inputs=[reg_username, reg_password, reg_confirm, reg_display, reg_email],
        outputs=[register_status],
    )

    # 历史记录相关函数
    def refresh_history_list(auth):
        """刷新历史记录列表"""
        if not auth or not auth.get("user_id"):
            return [], []
        
        user_id = auth["user_id"]
        conversations = fetch_user_conversations(user_id, limit=100)
        table_data = format_history_table(conversations)  # ✅ 自动生成序号
        
        # 生成下拉框选项：格式为 [(label, value), ...]
        # label 显示用户序号，value 保持数据库 ID
        choices = []
        for idx, conv in enumerate(conversations, start=1):  # ✅ 从1开始
            problem = conv.get("problem") or "（未填写主题）"
            conv_id = str(conv.get("id"))  # 真实数据库 ID（隐藏后台使用）
            rank_str = f"{idx:02d}"  # ✅ 格式化为 01, 02, 03...
            choices.append((f"#{rank_str} - {problem}", conv_id))
        
        return table_data, choices
    
    def view_history_detail(auth, selected_value):
        """查看历史记录详情"""
        if not auth or not auth.get("user_id"):
            return "请先登录。"
        
        if not selected_value:
            return "### 请从左侧选择一条对话记录查看详情"
        
        # selected_value 是下拉框的 value（即 conversation_id，字符串类型）
        try:
            conversation_id = int(selected_value)
        except (ValueError, TypeError):
            return "无效的对话ID。"
        
        user_id = auth["user_id"]
        
        # ✅ 获取所有用户的对话，找到该对话的排名
        all_conversations = fetch_user_conversations(user_id, limit=100)
        user_rank = None
        for idx, conv in enumerate(all_conversations, start=1):
            if conv.get("id") == conversation_id:
                user_rank = f"{idx:02d}"  # ✅ 格式化为 01, 02, 03...
                break
        
        conv = load_conversation_snapshot(conversation_id)
        if not conv:
            return "未找到该对话记录。"
        
        # 验证对话记录属于当前用户
        if conv.get("user_id") != user_id:
            return "您无权查看此对话记录。"
        
        messages = fetch_conversation_messages(conversation_id)
        detail_text = build_history_detail(conv, messages, user_rank)  # ✅ 传入序号
        return detail_text

    # 绑定历史记录相关事件
    def on_history_refresh(auth):
        """刷新历史记录列表"""
        table_data, dropdown_choices = refresh_history_list(auth)
        return gr.update(value=table_data), gr.update(choices=dropdown_choices)
    
    def on_view_detail(auth, selected_value):
        """查看历史记录详情"""
        detail = view_history_detail(auth, selected_value)
        return detail
    
    def on_delete_record(auth, selected_value):
        """删除选中的历史记录"""
        if not auth or not auth.get("user_id"):
            return "请先登录。", gr.update(value=""), gr.update(choices=[]), "### 请从左侧选择一条对话记录查看详情"
        
        if not selected_value:
            return "请先选择要删除的记录。", gr.update(value=[]), gr.update(choices=[]), gr.update(value="")
        
        try:
            conversation_id = int(selected_value)
        except (ValueError, TypeError):
            return "无效的对话ID。", gr.update(value=[]), gr.update(choices=[]), gr.update(value="")
        
        user_id = auth["user_id"]
        
        # 调用删除函数
        success, message = delete_conversation(conversation_id, user_id)
        
        if success:
            # 删除成功，刷新列表
            table_data, dropdown_choices = refresh_history_list(auth)
            status_msg = f"✅ {message}"
            return status_msg, gr.update(value=table_data), gr.update(choices=dropdown_choices), gr.update(value="### 记录已删除，列表已刷新")
        else:
            # 删除失败
            return f"❌ {message}", gr.update(value=[]), gr.update(choices=[]), gr.update(value="")
    
    history_refresh_btn.click(
        on_history_refresh,
        inputs=[auth_state],
        outputs=[history_table, history_select_dropdown]
    )
    
    history_view_btn.click(
        on_view_detail,
        inputs=[auth_state, history_select_dropdown],
        outputs=[history_detail]
    )
    
    # ✅ 新增：删除按钮绑定
    history_delete_btn.click(
        on_delete_record,
        inputs=[auth_state, history_select_dropdown],
        outputs=[history_delete_status, history_table, history_select_dropdown, history_detail]
    )
    
    # 下拉框选择变化时自动显示详情
    history_select_dropdown.change(
        on_view_detail,
        inputs=[auth_state, history_select_dropdown],
        outputs=[history_detail]
    )

    # 应用加载时执行初始化
    demo.load(start, None, [chat, mem_state])

# 主函数：启动应用
if __name__ == "__main__":
    demo.launch(
        server_name="0.0.0.0",
        server_port=7860,
        show_error=True
    )