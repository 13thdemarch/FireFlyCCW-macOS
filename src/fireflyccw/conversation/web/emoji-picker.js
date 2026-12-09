(() => {
  const t = window.FlyI18n.t;
  const RECENT_KEY = "fireflyccw.emoji.recent.v1";
  const MAX_RECENT = 24;
  const STICKER_TOKEN_RE = /\[\[sticker:([a-z0-9_-]+)\]\]/g;

  const FIREFLY_STICKERS = [
    {
      id: "happy",
      label: "开心", // i18n: keep (sticker label)
      name: "流萤 开心 耶 微笑 比耶 happy cheer smile", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_happy.png",
    },
    {
      id: "cake",
      label: "吃蛋糕卷", // i18n: keep (sticker label)
      name: "流萤 吃蛋糕 橡木蛋糕卷 甜点 好吃 饿 cake dessert", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_cake.png",
    },
    {
      id: "cat",
      label: "猫耳卖萌", // i18n: keep (sticker label)
      name: "流萤 猫耳 喵 卖萌 可爱 小猫 cat cute meow", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_cat.png",
    },
    {
      id: "thinking",
      label: "歪头思考", // i18n: keep (sticker label)
      name: "流萤 思考 疑惑 问号 想想 think curious", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_thinking.png",
    },
    {
      id: "sweat",
      label: "慌张擦汗", // i18n: keep (sticker label)
      name: "流萤 擦汗 慌张 尴尬 糟糕 累 sweat oops", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_sweat.png",
    },
    {
      id: "cry",
      label: "委屈泪目", // i18n: keep (sticker label)
      name: "流萤 委屈 哭 泪目 难过 可怜 cry sad", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_cry.png",
    },
    {
      id: "sunglasses",
      label: "墨镜耍帅", // i18n: keep (sticker label)
      name: "流萤 墨镜 酷 帅 点赞 sunglasses cool", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_sunglasses.png",
    },
    {
      id: "ignite",
      label: "点燃星海", // i18n: keep (sticker label)
      name: "流萤 点燃星海 加油 燃起来 努力 战斗 萨姆 ignite fire", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_ignite.png",
    },
    {
      id: "love",
      label: "比心", // i18n: keep (sticker label)
      name: "流萤 比心 喜欢 爱心 贴贴 温暖 love heart", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_love.png",
    },
    {
      id: "sleepy",
      label: "困困晚安", // i18n: keep (sticker label)
      name: "流萤 困 睡觉 晚安 打哈欠 揉眼睛 sleepy goodnight", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_sleepy.png",
    },
    {
      id: "angry",
      label: "鼓腮生气", // i18n: keep (sticker label)
      name: "流萤 生气 鼓腮 哼 不开心 气呼呼 angry pout", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_angry.png",
    },
    {
      id: "shock",
      label: "震惊呆愣", // i18n: keep (sticker label)
      name: "流萤 震惊 呆愣 惊讶 居然 意外 shock surprised", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_shock.png",
    },
    {
      id: "shy",
      label: "害羞捂脸", // i18n: keep (sticker label)
      name: "流萤 害羞 脸红 捂脸 不好意思 shy blush", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_shy.png",
    },
    {
      id: "tea",
      label: "喝热茶", // i18n: keep (sticker label)
      name: "流萤 喝茶 热茶 休息 放松 歇会儿 tea relax", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_tea.png",
    },
    {
      id: "notebook",
      label: "记手账", // i18n: keep (sticker label)
      name: "流萤 手账 记笔记 写日记 认真 notebook journal", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_notebook.png",
    },
    {
      id: "wave",
      label: "挥手打招呼", // i18n: keep (sticker label)
      name: "流萤 你好 挥手 嗨 拜拜 再见 wave hi bye", // i18n: keep (sticker search keywords)
      src: "assets/stickers/firefly_wave.png",
    },
  ];

  const STICKER_BY_ID = new Map(FIREFLY_STICKERS.map(sticker => [sticker.id, sticker]));
  const STICKER_ITEMS = FIREFLY_STICKERS.map(sticker => ({
    text: `[[sticker:${sticker.id}]]`,
    name: sticker.name,
    label: sticker.label,
    stickerId: sticker.id,
    src: sticker.src,
    sticker: true,
  }));

  const CATEGORIES = [
    { id: "recent", label: "最近", layout: "emoji", items: [] }, // i18n: keep (sticker label)
    { id: "stickers", label: "流萤贴图", layout: "sticker", items: STICKER_ITEMS }, // i18n: keep (sticker label)
    {
      id: "frequent",
      label: "常用", // i18n: keep (sticker label)
      layout: "emoji",
      items: [
        { text: "😊", name: "微笑 开心 happy smile" }, // i18n: keep (sticker search keywords)
        { text: "😄", name: "大笑 高兴 laugh joy" }, // i18n: keep (sticker search keywords)
        { text: "😆", name: "嘻嘻 哈哈 grin" }, // i18n: keep (sticker search keywords)
        { text: "🥰", name: "喜欢 温暖 可爱 love cute" }, // i18n: keep (sticker search keywords)
        { text: "🥹", name: "感动 泪目 委屈 touched" }, // i18n: keep (sticker search keywords)
        { text: "😅", name: "擦汗 尴尬 累 sweat oops" }, // i18n: keep (sticker search keywords)
        { text: "🤔", name: "思考 疑问 think" }, // i18n: keep (sticker search keywords)
        { text: "😮", name: "惊讶 意外 wow surprised" }, // i18n: keep (sticker search keywords)
        { text: "😳", name: "害羞 脸红 blush shy" }, // i18n: keep (sticker search keywords)
        { text: "😢", name: "难过 伤心 sad" }, // i18n: keep (sticker search keywords)
        { text: "😭", name: "大哭 哭泣 cry" }, // i18n: keep (sticker search keywords)
        { text: "😤", name: "生气 哼 鼓劲 angry hmph" }, // i18n: keep (sticker search keywords)
        { text: "🙄", name: "无语 白眼 speechless" }, // i18n: keep (sticker search keywords)
        { text: "😴", name: "困 睡觉 晚安 sleep" }, // i18n: keep (sticker search keywords)
        { text: "🫠", name: "融化 累瘫 melt" }, // i18n: keep (sticker search keywords)
        { text: "😌", name: "安心 释然 relieved" }, // i18n: keep (sticker search keywords)
        { text: "🫶", name: "比心 感谢 heart hands" }, // i18n: keep (sticker search keywords)
        { text: "👍", name: "点赞 很棒 good thumbs up" }, // i18n: keep (sticker search keywords)
        { text: "🙌", name: "欢呼 太好了 cheer" }, // i18n: keep (sticker search keywords)
        { text: "🙏", name: "拜托 谢谢 please thanks" }, // i18n: keep (sticker search keywords)
        { text: "✨", name: "闪耀 星星 火萤 sparkle star firefly" }, // i18n: keep (sticker search keywords)
        { text: "🌙", name: "月亮 夜空 晚安 moon night" }, // i18n: keep (sticker search keywords)
        { text: "🔥", name: "燃烧 点燃星海 燃起来 fire ignite" }, // i18n: keep (sticker search keywords)
        { text: "🍰", name: "蛋糕 橡木蛋糕卷 甜点 cake dessert" }, // i18n: keep (sticker search keywords)
      ],
    },
    {
      id: "faces",
      label: "表情", // i18n: keep (sticker label)
      layout: "emoji",
      items: [
        { text: "🙂", name: "轻笑 微笑 slight smile" }, // i18n: keep (sticker search keywords)
        { text: "😉", name: "眨眼 俏皮 wink" }, // i18n: keep (sticker search keywords)
        { text: "😁", name: "露齿笑 开心 beam" }, // i18n: keep (sticker search keywords)
        { text: "😋", name: "好吃 馋 甜点 yummy" }, // i18n: keep (sticker search keywords)
        { text: "😎", name: "墨镜 酷 帅 sunglasses cool" }, // i18n: keep (sticker search keywords)
        { text: "🥳", name: "庆祝 派对 party" }, // i18n: keep (sticker search keywords)
        { text: "🤗", name: "抱抱 拥抱 hug" }, // i18n: keep (sticker search keywords)
        { text: "🤭", name: "偷笑 捂嘴 giggle" }, // i18n: keep (sticker search keywords)
        { text: "🤫", name: "嘘 秘密 shh" }, // i18n: keep (sticker search keywords)
        { text: "🤨", name: "挑眉 怀疑 eyebrow" }, // i18n: keep (sticker search keywords)
        { text: "😐", name: "呆愣 面无表情 blank" }, // i18n: keep (sticker search keywords)
        { text: "😶", name: "沉默 无言 silent" }, // i18n: keep (sticker search keywords)
        { text: "😏", name: "得意 坏笑 smirk" }, // i18n: keep (sticker search keywords)
        { text: "😔", name: "失落 低落 pensive" }, // i18n: keep (sticker search keywords)
        { text: "😞", name: "沮丧 失望 disappointed" }, // i18n: keep (sticker search keywords)
        { text: "😣", name: "苦恼 纠结 persevere" }, // i18n: keep (sticker search keywords)
        { text: "😩", name: "好累 疲惫 weary" }, // i18n: keep (sticker search keywords)
        { text: "🥺", name: "可怜 拜托 pleading" }, // i18n: keep (sticker search keywords)
        { text: "😠", name: "发火 气人 angry" }, // i18n: keep (sticker search keywords)
        { text: "🤯", name: "震惊 炸裂 mind blown" }, // i18n: keep (sticker search keywords)
        { text: "😱", name: "吓一跳 惊呆 scream" }, // i18n: keep (sticker search keywords)
        { text: "😨", name: "害怕 慌 fearful" }, // i18n: keep (sticker search keywords)
        { text: "🤒", name: "生病 发烧 sick" }, // i18n: keep (sticker search keywords)
        { text: "🤧", name: "打喷嚏 感冒 sneeze" }, // i18n: keep (sticker search keywords)
        { text: "👋", name: "挥手 你好 再见 wave hi bye" }, // i18n: keep (sticker search keywords)
        { text: "👌", name: "好的 没问题 ok" }, // i18n: keep (sticker search keywords)
        { text: "✌️", name: "耶 胜利 peace" }, // i18n: keep (sticker search keywords)
        { text: "💪", name: "加油 努力 fight" }, // i18n: keep (sticker search keywords)
        { text: "👏", name: "鼓掌 夸夸 clap" }, // i18n: keep (sticker search keywords)
        { text: "🤝", name: "握手 合作 handshake" }, // i18n: keep (sticker search keywords)
        { text: "❤️", name: "爱心 喜欢 heart love" }, // i18n: keep (sticker search keywords)
        { text: "💕", name: "心动 贴贴 hearts" }, // i18n: keep (sticker search keywords)
      ],
    },
    {
      id: "firefly",
      label: "星海与日常", // i18n: keep (sticker label)
      layout: "emoji",
      items: [
        { text: "✨", name: "萤火 闪亮 sparkle firefly" }, // i18n: keep (sticker search keywords)
        { text: "🌟", name: "星星 星海 glowing star" }, // i18n: keep (sticker search keywords)
        { text: "⭐", name: "星光 star" }, // i18n: keep (sticker search keywords)
        { text: "🌠", name: "流星 许愿 shooting star" }, // i18n: keep (sticker search keywords)
        { text: "🌌", name: "银河 星海 milky way" }, // i18n: keep (sticker search keywords)
        { text: "🌙", name: "弯月 夜晚 moon" }, // i18n: keep (sticker search keywords)
        { text: "🔥", name: "点燃星海 火焰 fire" }, // i18n: keep (sticker search keywords)
        { text: "🦋", name: "蝴蝶 轻盈 butterfly" }, // i18n: keep (sticker search keywords)
        { text: "🍃", name: "晚风 树叶 breeze leaf" }, // i18n: keep (sticker search keywords)
        { text: "🌸", name: "樱花 春日手信 sakura flower" }, // i18n: keep (sticker search keywords)
        { text: "🌻", name: "向日葵 阳光 sunflower" }, // i18n: keep (sticker search keywords)
        { text: "🌈", name: "彩虹 晴天 rainbow" }, // i18n: keep (sticker search keywords)
        { text: "🌧️", name: "下雨 雨天 rain" }, // i18n: keep (sticker search keywords)
        { text: "☀️", name: "太阳 天晴 sun" }, // i18n: keep (sticker search keywords)
        { text: "🎇", name: "烟花 庆祝 fireworks" }, // i18n: keep (sticker search keywords)
        { text: "🎉", name: "礼花 恭喜 celebration" }, // i18n: keep (sticker search keywords)
        { text: "🍰", name: "橡木蛋糕卷 蛋糕 cake" }, // i18n: keep (sticker search keywords)
        { text: "🧁", name: "纸杯蛋糕 甜品 cupcake" }, // i18n: keep (sticker search keywords)
        { text: "🍮", name: "布丁 甜点 pudding" }, // i18n: keep (sticker search keywords)
        { text: "🍓", name: "草莓 水果 strawberry" }, // i18n: keep (sticker search keywords)
        { text: "☕", name: "咖啡 提神 coffee" }, // i18n: keep (sticker search keywords)
        { text: "🧋", name: "奶茶 饮品 boba tea" }, // i18n: keep (sticker search keywords)
        { text: "🍵", name: "热茶 休息 tea" }, // i18n: keep (sticker search keywords)
        { text: "🍜", name: "热菜 拉面 吃饭 ramen food" }, // i18n: keep (sticker search keywords)
        { text: "🐱", name: "猫耳 小猫 喵 cat" }, // i18n: keep (sticker search keywords)
        { text: "🐾", name: "猫爪 脚印 paw" }, // i18n: keep (sticker search keywords)
        { text: "📖", name: "手账 看书 笔记 notebook book" }, // i18n: keep (sticker search keywords)
        { text: "💌", name: "信笺 手信 letter" }, // i18n: keep (sticker search keywords)
        { text: "🎧", name: "耳机 听歌 music" }, // i18n: keep (sticker search keywords)
        { text: "🎮", name: "游戏 玩游戏 game" }, // i18n: keep (sticker search keywords)
        { text: "💻", name: "电脑 写代码 laptop code" }, // i18n: keep (sticker search keywords)
        { text: "🎀", name: "蝴蝶结 礼物 ribbon" }, // i18n: keep (sticker search keywords)
      ],
    },
    {
      id: "kaomoji",
      label: "颜文字", // i18n: keep (sticker label)
      layout: "kaomoji",
      items: [
        { text: "(´▽｀)", name: "微笑 温柔 开心 smile", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(｡•̀ᴗ-)✧", name: "俏皮 眨眼 wink", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(๑•̀ㅂ•́)و✧", name: "加油 干劲 fight", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(｡◕‿◕｡)", name: "期待 乖巧 cute", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "ヽ(✿ﾟ▽ﾟ)ノ", name: "开心 撒花 happy", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "ヾ(≧▽≦*)o", name: "超开心 欢呼 excited", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(*/ω＼*)", name: "害羞 捂脸 shy", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(〃∀〃)", name: "脸红 心动 blush", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(=^･ω･^=)", name: "小猫 猫耳 喵 cat", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(´・ω・｀)", name: "委屈 失落 sad", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(｡•́︿•̀｡)", name: "难过 撇嘴 upset", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(つд⊂)", name: "揉眼 哭泣 cry", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "QAQ", name: "泪目 难受 cry qaq", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(>_<)", name: "糟糕 尴尬 oops", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(；′⌒`)", name: "叹气 苦恼 sigh", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(°ー°〃)", name: "呆愣 擦汗 blank sweat", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(；一_一)", name: "无语 嫌弃 speechless", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(ง •̀_•́)ง", name: "努力 冲呀 cheer", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "(´-ω-`)", name: "安静 困 休息 sleepy", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "( ・∀・)", name: "轻松 淡定 calm", kaomoji: true }, // i18n: keep (sticker search keywords)
        { text: "o(*￣▽￣*)ブ", name: "得意 开心 proud", kaomoji: true }, // i18n: keep (sticker search keywords)
      ],
    },
  ];

  const ALL_ITEMS = [];
  const SEEN = new Set();
  for (const category of CATEGORIES) {
    for (const item of category.items) {
      if (SEEN.has(item.text)) continue;
      SEEN.add(item.text);
      ALL_ITEMS.push(item);
    }
  }
  const ITEM_BY_TEXT = new Map(ALL_ITEMS.map(item => [item.text, item]));

  function loadRecent() {
    try {
      const raw = window.localStorage?.getItem(RECENT_KEY);
      if (!raw) return [];
      const parsed = JSON.parse(raw);
      if (!Array.isArray(parsed)) return [];
      return parsed
        .filter(text => typeof text === "string" && text.length > 0 && text.length <= 48)
        .slice(0, MAX_RECENT);
    } catch {
      return [];
    }
  }

  function saveRecent(list) {
    try {
      window.localStorage?.setItem(RECENT_KEY, JSON.stringify(list.slice(0, MAX_RECENT)));
    } catch {
      // Ignore storage quota / privacy mode errors.
    }
  }

  function parseMessageSegments(rawText) {
    const source = String(rawText || "");
    const segments = [];
    let lastIndex = 0;
    let hasSticker = false;
    let hasText = false;
    STICKER_TOKEN_RE.lastIndex = 0;
    let match;
    while ((match = STICKER_TOKEN_RE.exec(source)) !== null) {
      const sticker = STICKER_BY_ID.get(match[1]);
      if (!sticker) continue;
      if (match.index > lastIndex) {
        const chunk = source.slice(lastIndex, match.index);
        if (chunk.trim()) hasText = true;
        segments.push({ type: "text", value: chunk });
      }
      hasSticker = true;
      segments.push({ type: "sticker", sticker });
      lastIndex = match.index + match[0].length;
    }
    if (lastIndex < source.length) {
      const tail = source.slice(lastIndex);
      if (tail.trim()) hasText = true;
      segments.push({ type: "text", value: tail });
    }
    return { segments, hasSticker, stickerOnly: hasSticker && !hasText };
  }

  function formatStickerPreview(text) {
    return String(text || "").replace(STICKER_TOKEN_RE, (full, id) => {
      const sticker = STICKER_BY_ID.get(id);
      return sticker ? t("[流萤 · {label}]", {label: t(sticker.label)}) : full;
    });
  }

  function renderMessageContent(container, rawText, { isAssistant = false, streaming = false } = {}) {
    const parsed = parseMessageSegments(rawText);
    if (!parsed.hasSticker) {
      if (isAssistant && window.fireflyMarkdown) {
        if (streaming && window.fireflyMarkdown.renderStreaming) {
          window.fireflyMarkdown.renderStreaming(container, rawText);
        } else {
          window.fireflyMarkdown.render(container, rawText);
        }
      } else {
        container.textContent = rawText;
      }
      return { hasSticker: false, stickerOnly: false };
    }

    container.replaceChildren();
    let stickerRow = null;
    for (const seg of parsed.segments) {
      if (seg.type === "text") {
        const trimmed = seg.value.trim();
        if (!trimmed) continue;
        stickerRow = null;
        const part = document.createElement("div");
        part.className = "message-text-segment";
        if (isAssistant && window.fireflyMarkdown) {
          if (streaming && window.fireflyMarkdown.renderStreaming) {
            window.fireflyMarkdown.renderStreaming(part, trimmed);
          } else {
            window.fireflyMarkdown.render(part, trimmed);
          }
        } else {
          part.textContent = trimmed;
        }
        container.append(part);
      } else {
        if (!stickerRow) {
          stickerRow = document.createElement("div");
          stickerRow.className = "chat-sticker-row";
          container.append(stickerRow);
        }
        const figure = document.createElement("figure");
        figure.className = "chat-sticker";
        figure.dataset.stickerId = seg.sticker.id;
        const img = document.createElement("img");
        img.className = "chat-sticker-img";
        img.src = seg.sticker.src;
        img.alt = t("流萤贴图：{label}", {label: t(seg.sticker.label)});
        img.title = t("流萤 · {label}", {label: t(seg.sticker.label)});
        img.draggable = false;
        figure.append(img);
        stickerRow.append(figure);
      }
    }
    return { hasSticker: true, stickerOnly: parsed.stickerOnly };
  }

  function createEmojiPicker(options = {}) {
    const wrap = document.getElementById("emoji-picker-wrap");
    const trigger = document.getElementById("emoji-trigger");
    const popover = document.getElementById("emoji-popover");
    const closeBtn = document.getElementById("emoji-popover-close");
    const searchInput = document.getElementById("emoji-search");
    const tabsHost = document.getElementById("emoji-tabs");
    const grid = document.getElementById("emoji-grid");
    const preview = document.getElementById("emoji-preview");
    const hint = document.querySelector(".emoji-hint");
    const input = document.getElementById("input");

    if (!wrap || !trigger || !popover || !tabsHost || !grid || !input) {
      return {
        close() {},
        setMode() {},
      };
    }

    let recent = loadRecent();
    let activeCategory = recent.length ? "recent" : "stickers";
    let isOpen = false;
    let savedSelection = null;
    const onSendSticker = typeof options.onSendSticker === "function" ? options.onSendSticker : null;

    function recordRecent(text) {
      recent = [text, ...recent.filter(item => item !== text)].slice(0, MAX_RECENT);
      saveRecent(recent);
    }

    function insertText(text) {
      const currentValue = input.value;
      const start =
        savedSelection && savedSelection.length === currentValue.length
          ? savedSelection.start
          : (input.selectionStart ?? currentValue.length);
      const end =
        savedSelection && savedSelection.length === currentValue.length
          ? savedSelection.end
          : (input.selectionEnd ?? start);
      const nextValue = currentValue.slice(0, start) + text + currentValue.slice(end);
      const caret = start + text.length;
      input.value = nextValue;
      input.focus();
      try {
        input.setSelectionRange(caret, caret);
      } catch {
        // Ignore if textarea is not selectable.
      }
      savedSelection = { start: caret, end: caret, length: nextValue.length };
      input.dispatchEvent(new Event("input", { bubbles: true }));
      recordRecent(text);
    }

    function renderTabs() {
      tabsHost.replaceChildren();
      const hasQuery = Boolean(searchInput?.value.trim());
      for (const category of CATEGORIES) {
        const btn = document.createElement("button");
        btn.type = "button";
        btn.className = "emoji-tab";
        btn.setAttribute("role", "tab");
        btn.dataset.emojiTab = category.id;
        btn.setAttribute("aria-selected", String(!hasQuery && activeCategory === category.id));
        btn.textContent = t(category.label);
        btn.onclick = () => {
          if (searchInput) searchInput.value = "";
          activeCategory = category.id;
          renderTabs();
          renderGrid();
        };
        tabsHost.append(btn);
      }
    }

    function labelFor(item) {
      if (item.sticker) return t("流萤 · {label}", {label: t(item.label)});
      const chinese = (item.name || "").split(/\s+/).filter(token => !/^[a-z0-9_-]+$/i.test(token));
      return chinese.length ? chinese.slice(0, 2).map(token => t(token)).join(" · ") : item.text;
    }

    function itemsForDisplay() {
      const query = (searchInput?.value || "").trim().toLowerCase();
      if (query) {
        const matched = ALL_ITEMS.filter(item =>
          item.text.toLowerCase().includes(query) || (item.name || "").toLowerCase().includes(query),
        );
        const allStickers = matched.length > 0 && matched.every(item => item.sticker);
        const allKaomoji = matched.length > 0 && matched.every(item => item.kaomoji);
        return {
          items: matched,
          layout: allStickers ? "sticker" : allKaomoji ? "kaomoji" : "emoji",
          emptyText: t("没有找到匹配的表情或贴图，换个关键词试试。"),
        };
      }
      if (activeCategory === "recent") {
        const recentItems = recent.map(text => ITEM_BY_TEXT.get(text) || { text, name: text, kaomoji: text.length > 4 });
        const allStickers = recentItems.length > 0 && recentItems.every(item => item.sticker);
        const allKaomoji = recentItems.length > 0 && recentItems.every(item => item.kaomoji);
        return {
          items: recentItems,
          layout: allStickers ? "sticker" : allKaomoji ? "kaomoji" : "emoji",
          emptyText: t("还没有最近使用的表情，去“流萤贴图”或“常用”里挑一个吧。"),
        };
      }
      const category = CATEGORIES.find(item => item.id === activeCategory) || CATEGORIES[1];
      return {
        items: category.items,
        layout: category.layout,
        emptyText: t("暂无表情。"),
      };
    }

    function renderGrid() {
      const { items, layout, emptyText } = itemsForDisplay();
      grid.dataset.layout = layout;
      if (hint) {
        hint.textContent = layout === "sticker"
          ? t("点击直发 · Shift 插入")
          : t("按住 Shift 连选");
      }
      grid.replaceChildren();
      if (!items.length) {
        const empty = document.createElement("p");
        empty.className = "emoji-empty";
        empty.textContent = emptyText;
        grid.append(empty);
        return;
      }
      for (const item of items) {
        const btn = document.createElement("button");
        btn.type = "button";
        const caption = labelFor(item);
        if (item.sticker) {
          btn.className = "emoji-item is-sticker";
          btn.dataset.stickerId = item.stickerId;
          const thumb = document.createElement("img");
          thumb.className = "emoji-sticker-thumb";
          thumb.src = item.src;
          thumb.alt = caption;
          thumb.draggable = false;
          const cap = document.createElement("span");
          cap.className = "emoji-sticker-label";
          cap.textContent = t(item.label);
          btn.append(thumb, cap);
          btn.title = t("{caption}（点击直接发送，Shift+点击插入输入框）", {caption});
          btn.setAttribute("aria-label", t("发送贴图 {caption}", {caption}));
        } else {
          btn.className = item.kaomoji ? "emoji-item is-kaomoji" : "emoji-item";
          btn.textContent = item.text;
          btn.title = `${item.text} ${caption}`;
          btn.setAttribute("aria-label", t("插入表情 {caption}", {caption}));
        }

        const previewLabel = item.sticker ? caption : `${item.text} ${caption}`;
        btn.addEventListener("mouseenter", () => {
          if (preview) preview.textContent = previewLabel;
        });
        btn.addEventListener("focus", () => {
          if (preview) preview.textContent = previewLabel;
        });
        btn.addEventListener("click", event => {
          if (item.sticker) {
            if (!event.shiftKey && !input.value.trim() && onSendSticker && onSendSticker(item.text)) {
              recordRecent(item.text);
              close({ focusInput: true });
              return;
            }
            insertText(item.text);
            if (!event.shiftKey) {
              close({ focusInput: true });
            } else if (activeCategory === "recent") {
              renderGrid();
            }
            return;
          }
          insertText(item.text);
          if (event.shiftKey) {
            if (activeCategory === "recent") renderGrid();
          } else {
            close({ focusInput: true });
          }
        });
        grid.append(btn);
      }
    }

    function open() {
      if (isOpen) return;
      savedSelection = {
        start: input.selectionStart ?? input.value.length,
        end: input.selectionEnd ?? input.value.length,
        length: input.value.length,
      };
      if (activeCategory === "recent" && !recent.length) {
        activeCategory = "stickers";
      }
      isOpen = true;
      popover.hidden = false;
      trigger.setAttribute("aria-expanded", "true");
      if (preview) preview.textContent = t("挑一个表情或贴图发给流萤");
      renderTabs();
      renderGrid();
      if (searchInput) {
        searchInput.value = "";
        searchInput.focus();
      }
    }

    function close({ focusInput = false } = {}) {
      if (!isOpen) return;
      isOpen = false;
      popover.hidden = true;
      trigger.setAttribute("aria-expanded", "false");
      if (searchInput) searchInput.value = "";
      if (focusInput) input.focus();
    }

    trigger.addEventListener("click", event => {
      event.stopPropagation();
      if (isOpen) {
        close({ focusInput: true });
      } else {
        open();
      }
    });

    if (closeBtn) {
      closeBtn.addEventListener("click", () => close({ focusInput: true }));
    }

    if (searchInput) {
      searchInput.addEventListener("input", () => {
        renderTabs();
        renderGrid();
      });
      searchInput.addEventListener("keydown", event => {
        if (event.key === "Escape") {
          event.preventDefault();
          close({ focusInput: true });
        }
      });
    }

    popover.addEventListener("keydown", event => {
      if (event.key === "Escape") {
        event.preventDefault();
        close({ focusInput: true });
      }
    });

    document.addEventListener("pointerdown", event => {
      if (!isOpen) return;
      if (wrap.contains(event.target)) return;
      close();
    });

    document.addEventListener("keydown", event => {
      if (isOpen && event.key === "Escape") {
        event.preventDefault();
        close({ focusInput: true });
      }
    });

    function setMode(mode) {
      const visible = mode === "chat";
      wrap.hidden = !visible;
      if (!visible) close();
    }

    return {
      open,
      close,
      setMode,
      isOpen: () => isOpen,
    };
  }

  window.FireflyStickers = {
    list: FIREFLY_STICKERS,
    get: id => STICKER_BY_ID.get(id) || null,
    parse: parseMessageSegments,
    renderContent: renderMessageContent,
    formatPreview: formatStickerPreview,
  };

  window.FireflyEmojiPicker = {
    init(options) {
      const instance = createEmojiPicker(options);
      window.FireflyEmojiPicker.instance = instance;
      return instance;
    },
    instance: null,
  };
})();
