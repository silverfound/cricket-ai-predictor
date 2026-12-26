
let liveMatches = [], upcomingMatches = [], finishedMatches = [], currentTab = 'live';
let allowedPredictionMatchIds = new Set();

function getMatchResultText(match) {
    const metadata = match?.provider_metadata || {};
    const values = [match?.result_text, match?.result, match?.status_note, match?.status_str,
        metadata?.result, metadata?.status_note, match?.status]
        .filter(value => typeof value === "string" && value.trim());
    const seen = new Set();
    const useful = values.filter(value => {
        const key = value.trim().toLowerCase().replace(/\s+/g, " ");
        if (/^(?:finished|complete|completed|match finished|match completed|ended|full time)$/.test(key)) return false;
        if (seen.has(key)) return false;
        seen.add(key);
        return true;
    });
    return useful.join(" | ").trim();
}

function cleanCricketTeamLabel(value) {
    let label = String(value || "").trim();
    label = label.replace(/\s*\((?:NPL|IPL|PSL|BBL|WBBL|BPL|CPL|WCPL|LPL|ILT20|SA20|MLC|WPL|T10|The Hundred)\)\s*$/i, "");
    label = label.replace(/\s*\((?:W|Women)\)\s*$/i, " Women");
    return label.replace(/\s+/g, " ").trim();
}

function normalizeCricketTeamName(value) {
    return cleanCricketTeamLabel(value).toLowerCase()
        .replace(/&/g, " and ")
        .replace(/[^a-z0-9]+/g, " ").trim().replace(/\s+/g, " ");
}

let cricketTeamAliasIndex = {};
let cricketTeamAliasLoadPromise = null;

function canonicalCricketTeamName(value) {
    const cleaned = cleanCricketTeamLabel(value);
    if (!cleaned) return "";
    return cricketTeamAliasIndex[normalizeCricketTeamName(cleaned)] || cleaned;
}

async function ensureCricketTeamAliases() {
    if (!cricketTeamAliasLoadPromise) {
        cricketTeamAliasLoadPromise = (async () => {
            try {
                const response = await fetch("data/team_aliases.json?ts=" + Date.now(), { cache: "no-store" });
                if (!response.ok) throw new Error("HTTP " + response.status);
                const data = await response.json();
                const aliases = data && data.aliases && typeof data.aliases === "object" ? data.aliases : {};
                const index = {};
                Object.entries(aliases).forEach(([alias, canonical]) => {
                    const key = normalizeCricketTeamName(alias);
                    if (key && typeof canonical === "string" && canonical.trim()) index[key] = cleanCricketTeamLabel(canonical);
                });
                cricketTeamAliasIndex = index;
            } catch (error) {
                console.error("Shared cricket team alias registry unavailable", error);
                cricketTeamAliasIndex = {};
            }
        })();
    }
    return cricketTeamAliasLoadPromise;
}

function cricketTeamNamesEquivalent(left, right) {
    const a = normalizeCricketTeamName(canonicalCricketTeamName(left));
    const b = normalizeCricketTeamName(canonicalCricketTeamName(right));
    return Boolean(a && b && a === b);
}

function cricketWinnerAliasMatchesTeam(winner, team, opponent) {
    if (cricketTeamNamesEquivalent(winner, team)) return true;
    const alias = normalizeCricketTeamName(canonicalCricketTeamName(winner)).split(" ").filter(Boolean);
    const full = normalizeCricketTeamName(canonicalCricketTeamName(team)).split(" ").filter(Boolean);
    const other = normalizeCricketTeamName(canonicalCricketTeamName(opponent)).split(" ").filter(Boolean);
    if (!alias.length || alias.length >= full.length) return false;
    const isUniquePrefix = alias.length > 1 && alias.every((token, index) => token === full[index])
        && !alias.every((token, index) => token === other[index]);
    const isUniqueInitialPrefix = alias.length > 1 && alias[0].length === 1
        && full[0] && full[0].startsWith(alias[0])
        && alias.slice(1).every((token, index) => token === full[index + 1])
        && !(other[0] && other[0].startsWith(alias[0])
            && alias.slice(1).every((token, index) => token === other[index + 1]));
    // Some providers shorten "Chitwan Rhinos" to "Chitwan". Accept a
    // one-token leading name only when it uniquely identifies one fixture side.
    const isUniqueFirstToken = alias.length === 1 && alias[0] === full[0]
        && !other.includes(alias[0]);
    const isUniqueFinalToken = alias.length === 1 && alias[0] === full[full.length - 1]
        && !other.includes(alias[0]);
    return isUniquePrefix || isUniqueInitialPrefix || isUniqueFirstToken || isUniqueFinalToken;
}

function resolveResultWinnerTeam(resultText, team1, team2) {
    const text = String(resultText || "");
    const winnerCandidates = [];
    const pattern = /([^|;\n.!]+?)\s+(?:won|beat|defeated)\b/ig;
    let match;
    while ((match = pattern.exec(text)) !== null) {
        const candidate = match[1].trim().replace(/^(?:(?:match|result|finished|completed|complete|ended|full time)\s*[-:|]?\s*)+/i, "");
        if (candidate) winnerCandidates.push(candidate);
    }
    const resolvedWinners = new Set();
    winnerCandidates.forEach(winner => {
        const winnerIsTeam1 = cricketWinnerAliasMatchesTeam(winner, team1, team2);
        const winnerIsTeam2 = cricketWinnerAliasMatchesTeam(winner, team2, team1);
        if (winnerIsTeam1 === winnerIsTeam2) return;
        resolvedWinners.add(canonicalCricketTeamName(winnerIsTeam1 ? team1 : team2));
    });
    return resolvedWinners.size === 1 ? [...resolvedWinners][0] : "";
}

function resultWinnerMatchesTeam(resultText, predictedTeam, team1, team2) {
    const winner = resolveResultWinnerTeam(resultText, team1, team2);
    return Boolean(winner && cricketTeamNamesEquivalent(predictedTeam, winner));
}

function isSameLocalMatchDay(timestampSeconds, now = new Date()) {
    const startSeconds = Number(timestampSeconds);
    if (!Number.isFinite(startSeconds) || startSeconds <= 0) return false;
    const matchDate = new Date(startSeconds * 1000);
    return matchDate.getFullYear() === now.getFullYear()
        && matchDate.getMonth() === now.getMonth()
        && matchDate.getDate() === now.getDate();
}

function getPostTossPredictionKey(tossWinner, team1, team2, decision) {
    if (!["bat", "field"].includes(String(decision || ""))) return "";
    const winner = canonicalCricketTeamName(tossWinner);
    const first = canonicalCricketTeamName(team1);
    const second = canonicalCricketTeamName(team2);
    if (!winner || !first || !second || cricketTeamNamesEquivalent(first, second)) return "";
    if (cricketTeamNamesEquivalent(winner, first)) return `t1_${decision}`;
    if (cricketTeamNamesEquivalent(winner, second)) return `t2_${decision}`;
    return "";
}

function classifyMatchStatus(match, nowSeconds = Math.floor(Date.now() / 1000)) {
    const metadata = match?.provider_metadata || {};
    const asFlag = value => {
        if (value === true || value === 1) return true;
        if (typeof value === "string") return ["true", "yes", "1"].includes(value.trim().toLowerCase());
        return false;
    };
    const ended = asFlag(match?.match_ended) || asFlag(match?.matchEnded)
        || asFlag(metadata.matchEnded) || asFlag(metadata.match_ended);
    if (ended) return "finished";

    const started = asFlag(match?.match_started) || asFlag(match?.matchStarted)
        || asFlag(metadata.matchStarted) || asFlag(metadata.match_started);
    const status = [getMatchResultText(match), match?.status].filter(value => typeof value === "string" && value.trim()).join(" ").toLowerCase();
    const startSeconds = Number(match?.timestamp_start);
    const hasStartTime = Number.isFinite(startSeconds) && startSeconds > 0;
    const terminalText = status.replace(/\binnings?\s+(?:is\s+)?completed?\b/g, " ");
    const hasResultEvidence = /\b(result|won|lost|beat|defeated|drawn?|tied|abandoned|cancelled|canceled|no result)\b/.test(terminalText);
    const isLive = started || /\b(live|in progress|break|stumps|innings|in play|day [1-5]|lunch|tea|drinks|rain delay|bad light)\b/.test(status);
    const isFinished = /\b(match\s+(?:is\s+)?(?:completed|finished|ended)|result|won|lost|beat|defeated|drawn?|tied|abandoned|cancelled|canceled|no result)\b/.test(terminalText)
        || /^(?:finished|complete|completed)$/.test(terminalText.trim());
    // Explicit result/ended evidence wins. A generic provider "Finished" label
    // must not override a confirmed in-progress fixture (seen in T10 feeds).
    if (hasResultEvidence) return "finished";
    if (isLive) return "live";
    if (isFinished && hasStartTime && startSeconds > nowSeconds) return "upcoming";
    if (isFinished) return "finished";
    if (hasStartTime && startSeconds > nowSeconds) return "upcoming";
    return "unknown";
}

// ==========================================
// NAME MAPPING (shared data/team_aliases.json registry)
// ==========================================

// ==========================================
// ILMI DATA (DICTIONARY & CONSTANTS)
// ==========================================
const abjadValues = {
    'ا': 1, 'ب': 2, 'ج': 3, 'د': 4, 'ہ': 5, 'و': 6, 'ز': 7, 'ح': 8, 'ط': 9,
    'ی': 10, 'ک': 20, 'ل': 30, 'م': 40, 'ن': 50, 'س': 60, 'ع': 70, 'ف': 80, 'ص': 90,
    'ق': 100, 'ر': 200, 'ش': 300, 'ت': 400, 'پ': 2, 'چ': 3, 'ٹ': 400, 'ڈ': 4, 'ڑ': 200, 'ژ': 7, 'گ': 20, 'ے': 10, 'آ': 1, 'ھ': 5, 'ؤ': 6, 'ئ': 10, 'ۃ': 5
};

const urduNumbers = { 0:"صفر",1:"ایک",2:"دو",3:"تین",4:"چار",5:"پانچ",6:"چھ",7:"سات",8:"آٹھ",9:"نو",10:"دس",11:"گیارہ",12:"بارہ",13:"تیرہ",14:"چودہ",15:"پندرہ",16:"سولہ",17:"سترہ",18:"اٹھارہ",19:"انیس",20:"بیس",21:"اکیس",22:"بائیس",23:"تیئیس",24:"چوبیس",25:"پچیس",26:"چھبیس",27:"ستائیس",28:"اٹھائیس",29:"انتیس",30:"تیس",31:"اکتیس",32:"بتیس",33:"تینتیس",34:"چونتیس",35:"پینتیس",36:"چھتیس",37:"سینتیس",38:"اڑتیس",39:"انتالیس",40:"چالیس",41:"اکتالیس",42:"بیالیس",43:"تینتالیس",44:"چوالیس",45:"پینتالیس",46:"چھیالیس",47:"سینتالیس",48:"اڑتالیس",49:"انچاس",50:"پچاس",51:"اکاون",52:"باون",53:"ترپن",54:"چون",55:"پچپن",56:"چھپن",57:"ستاون",58:"اٹھاون",59:"انسٹھ",60:"ساٹھ",61:"اکسٹھ",62:"باسٹھ",63:"تریسٹھ",64:"چونسٹھ",65:"پینسٹھ",66:"چھیاسٹھ",67:"سڑسٹھ",68:"اڑسٹھ",69:"انہتر",70:"ستر",71:"اکہتر",72:"بہتر",73:"تہتر",74:"چوہتر",75:"پچہتر",76:"چھہتر",77:"ستتر",78:"اٹھہتر",79:"اناسی",80:"اسی",81:"اکاسی",82:"بیاسی",83:"تراسی",84:"چوراسی",85:"پچاسی",86:"چھیاسی",87:"ستاسی",88:"اٹھاسی",89:"نواسی",90:"نوے",91:"اکانوے",92:"بانوے",93:"ترانوے",94:"چورانوے",95:"پچانوے",96:"چھیانوے",97:"ستانوے",98:"اٹھانوے",99:"ننانوے",100:"سو" };

const urduMonths = ["محرم", "صفر", "ربیع الاول", "ربیع الثانی", "جمادی الاول", "جمادی الثانی", "رجب", "شعبان", "رمضان", "شوال", "ذیقعد", "ذی الحج"];
const urduDays = { 0: "اتوار", 1: "پیر", 2: "منگل", 3: "بدھ", 4: "جمعرات", 5: "جمعہ", 6: "ہفتہ" };

// --- TEAMS DICTIONARY (Inme aap saari teams add karenge jo aapne list bheji thi) ---
// Main sirf kuch important teams yahan dikha raha hoon, aap apni bheji hui saari lists yahan add kar dein
const urduTeams = {
    // International teams
    "Afghanistan": "افغانستان",
    "Australia": "آسٹریلیا",
    "Bangladesh": "بنگلہ دیش",
    "England": "انگلینڈ",
    "India": "بھارت",
    "Ireland": "آئرلینڈ",
    "New Zealand": "نیوزی لینڈ",
    "Pakistan": "پاکستان",
    "South Africa": "جنوبی افریقہ",
    "Sri Lanka": "سری لنکا",
    "West Indies": "ویسٹ انڈیز",
    "Zimbabwe": "زمبابوے",
    "United Arab Emirates": "متحدہ عرب امارات",
    "UAE": "متحدہ عرب امارات",
    "Oman": "عمان",

    // Teams already referenced in the project
    "Auckland Hearts": "آکلینڈ ہارٹس",
    "Canterbury Magicians": "کینٹربری میجیشنز",
    "Otago Sparks": "اوٹاگو اسپارکس",
    "Wellington Blaze": "ویلنگٹن بلیز",
    "Antigua & Barbuda Falcons": "انٹیگوا اور باربوڈا فالکنز",
    "St Kitts & Nevis Patriots": "سینٹ کٹس اور نیوس پیٹریاٹس",
    "Saint Lucia Kings": "سینٹ لوشیا کنگز",
    "St Lucia Kings": "سینٹ لوشیا کنگز",
    "Northern Brave": "ناردرن بریو",
    "Northern Brave Women": "ناردرن بریو ویمن",
    "Central Hinds": "سینٹرل ہائنڈز",
    "Sudurpaschim Royals": "سُدور پشچم رائلز",
    "Dolphins": "ڈولفنز",
    "Western Province": "ویسٹرن پروونس",
    "Abu Dhabi Knight Riders": "ابوظہبی نائٹ رائیڈرز",
    "Desert Vipers": "ڈیزرٹ وائپرز",
    "Dubai Capitals": "دبئی کیپیٹلز",
    "Gulf Giants": "گلف جائنٹس",
    "MI Emirates": "ایم آئی ایمریٹس",
    "Sharjah Warriorz": "شارجہ واریئرز",
    "Sharjah Warriors": "شارجہ واریئرز",
    "Hobart Hurricanes Women": "ہوبارٹ ہریکینز ویمن",
    "Melbourne Renegades Women": "میلبرن رینیگیڈز ویمن",
    "Melbourne Stars Women": "میلبرن اسٹارز ویمن"
};

// ILT20 franchise names (official full-name display mapping).
Object.assign(urduTeams, {
    "Abu Dhabi Knight Riders": "ابوظہبی نائٹ رائیڈرز",
    "Desert Vipers": "ڈیزرٹ وائپرز",
    "Dubai Capitals": "دبئی کیپیٹلز",
    "Gulf Giants": "گلف جائنٹس",
    "MI Emirates": "ایم آئی ایمریٹس",
    "Sharjah Warriorz": "شارجہ واریئرز"
});

// --- ADDITIONAL INTERNATIONAL WOMEN + ASSOCIATE + LEAGUE TEAM NAMES ---
Object.assign(urduTeams, {
    "Argentina": "ارجنٹینا", "Austria": "آسٹریا", "Bahrain": "بحرین",
    "Belgium": "بیلجیم", "Bermuda": "برمودا", "Bhutan": "بھوٹان",
    "Botswana": "بوٹسوانا", "Brazil": "برازیل", "Canada": "کینیڈا",
    "Cayman Islands": "کیمین آئی لینڈز", "China": "چین", "Cook Islands": "کک آئی لینڈز",
    "Croatia": "کروشیا", "Czech Republic": "چیک ریپبلک", "Denmark": "ڈنمارک",
    "Estonia": "ایسٹونیا", "Fiji": "فجی", "Finland": "فن لینڈ",
    "France": "فرانس", "Germany": "جرمنی", "Gibraltar": "جبرالٹر",
    "Greece": "یونان", "Guernsey": "گرنزی", "Hong Kong": "ہانگ کانگ",
    "Hungary": "ہنگری", "Indonesia": "انڈونیشیا", "Isle of Man": "آئل آف مین",
    "Italy": "اٹلی", "Japan": "جاپان", "Jersey": "جرسی",
    "Kenya": "کینیا", "Kuwait": "کویت", "Luxembourg": "لکسمبرگ",
    "Malaysia": "ملائیشیا", "Maldives": "مالدیپ", "Malta": "مالٹا",
    "Mexico": "میکسیکو", "Mongolia": "منگولیا", "Mozambique": "موزمبیق",
    "Namibia": "نمیبیا", "Nepal": "نیپال", "Netherlands": "نیدرلینڈز",
    "Nigeria": "نائجیریا", "Norway": "ناروے", "Papua New Guinea": "پاپوا نیو گنی",
    "Philippines": "فلپائن", "Portugal": "پرتگال", "Qatar": "قطر",
    "Romania": "رومانیہ", "Rwanda": "روانڈا", "Saudi Arabia": "سعودی عرب",
    "Scotland": "اسکاٹ لینڈ", "Serbia": "سربیا", "Singapore": "سنگاپور",
    "Spain": "اسپین", "Thailand": "تھائی لینڈ", "Turkey": "ترکی",
    "Uganda": "یوگنڈا", "United States": "امریکہ", "USA": "امریکہ",
    "Vanuatu": "وانواتو", "Zambia": "زیمبیا",

    "Afghanistan Women": "افغانستان ویمن", "Australia Women": "آسٹریلیا ویمن",
    "Bangladesh Women": "بنگلہ دیش ویمن", "England Women": "انگلینڈ ویمن",
    "India Women": "بھارت ویمن", "Ireland Women": "آئرلینڈ ویمن",
    "New Zealand Women": "نیوزی لینڈ ویمن", "Pakistan Women": "پاکستان ویمن",
    "South Africa Women": "جنوبی افریقہ ویمن", "Sri Lanka Women": "سری لنکا ویمن",
    "West Indies Women": "ویسٹ انڈیز ویمن", "Zimbabwe Women": "زمبابوے ویمن",
    "Scotland Women": "اسکاٹ لینڈ ویمن", "Thailand Women": "تھائی لینڈ ویمن",
    "UAE Women": "متحدہ عرب امارات ویمن", "United Arab Emirates Women": "متحدہ عرب امارات ویمن",
    "Netherlands Women": "نیدرلینڈز ویمن", "Nepal Women": "نیپال ویمن",
    "USA Women": "امریکہ ویمن", "United States Women": "امریکہ ویمن",

    "Chennai Super Kings": "چنئی سپر کنگز", "Delhi Capitals": "دہلی کیپیٹلز",
    "Gujarat Titans": "گجرات ٹائٹنز", "Kolkata Knight Riders": "کولکتہ نائٹ رائیڈرز",
    "Lucknow Super Giants": "لکھنؤ سپر جائنٹس", "Mumbai Indians": "ممبئی انڈینز",
    "Punjab Kings": "پنجاب کنگز", "Rajasthan Royals": "راجستھان رائلز",
    "Royal Challengers Bengaluru": "رائل چیلنجرز بنگلورو", "Royal Challengers Bangalore": "رائل چیلنجرز بنگلورو",
    "Sunrisers Hyderabad": "سن رائزرز حیدرآباد",

    "Lahore Qalandars": "لاہور قلندرز", "Karachi Kings": "کراچی کنگز",
    "Islamabad United": "اسلام آباد یونائیٹڈ", "Peshawar Zalmi": "پشاور زلمی",
    "Quetta Gladiators": "کوئٹہ گلیڈی ایٹرز", "Multan Sultans": "ملتان سلطانز",
    "Hyderabad Kingsmen": "حیدرآباد کنگزمین", "Pindiz": "پنڈیز",

    "Biratnagar Kings": "بیرات نگر کنگز",
    "Chitwan Rhinos": "چتوان رائنو ز",
    "Janakpur Bolts": "جنک پور بولٹس",
    "Karnali Yaks": "کرنالی یاکس",
    "Kathmandu Gorkhas": "کھٹمنڈو گورکھاز",
    "Kathmandu Gurkhas": "کھٹمنڈو گورکھاز",
    "Lumbini Lions": "لمبنی لائنز",
    "Pokhara Avengers": "پوکھرا ایونجرز",
    "Sudurpaschim Royals": "سدورپشچم رائلز",
    "Sudur Paschim Royals": "سدورپشچم رائلز",
    "Karnali Yaks": "کرنالی یاکس",

    "Durban's Super Giants": "ڈربن سپر جائنٹس", "Joburg Super Kings": "جوبرگ سپر کنگز",
    "MI Cape Town": "ایم آئی کیپ ٹاؤن", "Paarl Royals": "پارل رائلز",
    "Pretoria Capitals": "پریٹوریا کیپیٹلز", "Sunrisers Eastern Cape": "سن رائزرز ایسٹرن کیپ",

    "MI New York": "ایم آئی نیو یارک", "Washington Freedom": "واشنگٹن فریڈم",
    "San Francisco Unicorns": "سان فرانسسکو یونیکورنز", "Texas Super Kings": "ٹیکساس سپر کنگز",
    "Seattle Orcas": "سیٹل اورکاز", "LA Knight Riders": "ایل اے نائٹ رائیڈرز",

    "Hobart Hurricanes": "ہوبارٹ ہریکینز", "Melbourne Renegades": "میلبرن رینیگیڈز",
    "Melbourne Stars": "میلبرن اسٹارز", "Sydney Sixers": "سڈنی سکسرز",
    "Sydney Thunder": "سڈنی تھنڈر", "Perth Scorchers": "پرتھ اسکارچرز",
    "Brisbane Heat": "برسبین ہیٹ", "Adelaide Strikers": "ایڈیلیڈ اسٹرائیکرز",
    "Birmingham Phoenix": "برمنگھم فینکس", "London Spirit": "لندن اسپرٹ",
    "Manchester Super Giants": "مانچسٹر سپر جائنٹس", "MI London": "ایم آئی لندن",
    "Southern Brave": "سدرن بریو", "Sunrisers Leeds": "سن رائزرز لیڈز",
    "Trent Rockets": "ٹرینٹ راکٹس", "Welsh Fire": "ویلش فائر",
    "Adelaide Strikers Women": "ایڈیلیڈ اسٹرائیکرز ویمن",
    "Brisbane Heat Women": "برسبین ہیٹ ویمن",
    "Sydney Sixers Women": "سڈنی سکسرز ویمن",
    "Sydney Thunder Women": "سڈنی تھنڈر ویمن",
    "Perth Scorchers Women": "پرتھ اسکارچرز ویمن",
    "Hobart Hurricanes Women": "ہوبارٹ ہریکینز ویمن",
    "Melbourne Stars Women": "میلبرن اسٹارز ویمن",
    "Melbourne Renegades Women": "میلبرن رینیگیڈز ویمن",
    "Queensland": "کوئنز لینڈ", "New South Wales": "نیو ساؤتھ ویلز",
    "Victoria": "وکٹوریا", "Western Australia": "ویسٹرن آسٹریلیا",
    "South Australia": "ساؤتھ آسٹریلیا", "Tasmania": "تسمانیہ",
    "Northern Districts": "ناردرن ڈسٹرکٹس", "Central Districts": "سینٹرل ڈسٹرکٹس",
    "Auckland": "آکلینڈ", "Canterbury": "کینٹربری", "Otago": "اوٹاگو", "Wellington": "ویلنگٹن"
});

// Current Abu Dhabi T10 2026 franchise names (official tournament roster).
Object.assign(urduTeams, {
    "UAE Bulls": "یو اے ای بلز",
    "Yas Lions": "یاس لائنز",
    "Royal Desert Champions": "رائل ڈیزرٹ چیمپئنز",
    "Emirates Eagles": "امارات ایگلز",
    "United Tigers": "یونائیٹڈ ٹائیگرز",
    "Arabian Aces": "عربین ایسز",
    "Trinbago Knight Riders": "ٹرینیباگو نائٹ رائیڈرز",
    "Guyana Amazon Warriors": "گیانا ایمازون وارئیرز",
    "Barbados Tridents": "بارباڈوس ٹرائیڈنٹس",
    "Jamaica Kingsmen": "جمیکا کنگز مین",
    "Rajshahi Warriors": "راجشاہی وارئیرز",
    "Chattogram Royals": "چٹگرام رائلز",
    "Sylhet Titans": "سلہٹ ٹائٹنز",
    "Rangpur Riders": "رنگپور رائیڈرز",
    "Dhaka Capitals": "ڈھاکہ کیپیٹلز",
    "Noakhali Express": "نوکھالی ایکسپریس",
    "Akcel United Kabul": "اکسل یونائیٹڈ کابل",
    "Balkh Zwanan": "بلخ جوانان",
    "Kandahar Warriors": "قندھار وارئیرز",
    "Nangarhar Cosmic": "ننگرہار کاسمک",
    "Paktia": "پکتیا"
});

// Domestic provincial/county sides are intentionally excluded from Ilmi mappings.
[
    "Auckland Hearts","Canterbury Magicians","Otago Sparks","Wellington Blaze",
    "Northern Brave","Northern Brave Women","Central Hinds","Dolphins","Western Province",
    "Queensland","New South Wales","Victoria","Western Australia","South Australia","Tasmania",
    "Northern Districts","Central Districts","Auckland","Canterbury","Otago","Wellington"
].forEach(name => delete urduTeams[name]);

// Explicit Urdu spellings for all 112 international sides in the Cricsheet training subset.
Object.assign(urduTeams, {
    "Afghanistan": "افغانستان",
    "Africa XI": "افریقہ الیون",
    "Argentina": "ارجنٹائن",
    "Asia XI": "ایشیا الیون",
    "Australia": "آسٹریلیا",
    "Austria": "آسٹریا",
    "Bahamas": "بہاماس",
    "Bahrain": "بحرین",
    "Bangladesh": "بنگلہ دیش",
    "Barbados": "بارباڈوس",
    "Belgium": "بیلجیم",
    "Belize": "بیلیز",
    "Bermuda": "برمودا",
    "Bhutan": "بھوٹان",
    "Botswana": "بوٹسوانا",
    "Brazil": "برازیل",
    "Bulgaria": "بلغاریہ",
    "Cambodia": "کمبوڈیا",
    "Cameroon": "کیمرون",
    "Canada": "کینیڈا",
    "Cayman Islands": "کیمین آئی لینڈز",
    "Chile": "چلی",
    "China": "چین",
    "Cook Islands": "کک آئی لینڈز",
    "Costa Rica": "کوسٹا ریکا",
    "Croatia": "کروشیا",
    "Cyprus": "قبرص",
    "Czech Republic": "جمہوریہ چیک",
    "Denmark": "ڈنمارک",
    "England": "انگلینڈ",
    "Estonia": "ایسٹونیا",
    "Eswatini": "ایسواتینی",
    "Fiji": "فجی",
    "Finland": "فن لینڈ",
    "France": "فرانس",
    "Gambia": "گیمبیا",
    "Germany": "جرمنی",
    "Ghana": "گھانا",
    "Gibraltar": "جبرالٹر",
    "Greece": "یونان",
    "Guernsey": "گرنزی",
    "Hong Kong": "ہانگ کانگ",
    "Hungary": "ہنگری",
    "ICC World XI": "آئی سی سی ورلڈ الیون",
    "India": "بھارت",
    "Indonesia": "انڈونیشیا",
    "Iran": "ایران",
    "Ireland": "آئرلینڈ",
    "Isle of Man": "آئل آف مین",
    "Israel": "اسرائیل",
    "Italy": "اٹلی",
    "Ivory Coast": "آئیوری کوسٹ",
    "Japan": "جاپان",
    "Jersey": "جرسی",
    "Kenya": "کینیا",
    "Kuwait": "کویت",
    "Lesotho": "لیسوتھو",
    "Luxembourg": "لکسمبرگ",
    "Malawi": "ملاوی",
    "Malaysia": "ملائیشیا",
    "Maldives": "مالدیپ",
    "Mali": "مالی",
    "Malta": "مالٹا",
    "Mexico": "میکسیکو",
    "Mongolia": "منگولیا",
    "Mozambique": "موزمبیق",
    "Myanmar": "میانمار",
    "Namibia": "نمیبیا",
    "Nepal": "نیپال",
    "Netherlands": "نیدرلینڈز",
    "New Zealand": "نیوزی لینڈ",
    "Nigeria": "نائجیریا",
    "Norway": "ناروے",
    "Oman": "عمان",
    "Pakistan": "پاکستان",
    "Panama": "پاناما",
    "Papua New Guinea": "پاپوا نیو گنی",
    "Peru": "پیرو",
    "Philippines": "فلپائن",
    "Portugal": "پرتگال",
    "Qatar": "قطر",
    "Romania": "رومانیہ",
    "Rwanda": "روانڈا",
    "Samoa": "ساموا",
    "Saudi Arabia": "سعودی عرب",
    "Scotland": "اسکاٹ لینڈ",
    "Serbia": "سربیا",
    "Seychelles": "سیشلز",
    "Sierra Leone": "سیرا لیون",
    "Singapore": "سنگاپور",
    "Slovenia": "سلووینیا",
    "South Africa": "جنوبی افریقہ",
    "South Korea": "جنوبی کوریا",
    "Spain": "اسپین",
    "Sri Lanka": "سری لنکا",
    "St Helena": "سینٹ ہیلینا",
    "Suriname": "سورینام",
    "Swaziland": "سوازی لینڈ",
    "Sweden": "سویڈن",
    "Switzerland": "سوئٹزرلینڈ",
    "Tanzania": "تنزانیہ",
    "Thailand": "تھائی لینڈ",
    "Timor-Leste": "تیمور لیستے",
    "Turkey": "ترکی",
    "Turks and Caicos Island": "ٹرکس اینڈ کیکوس آئی لینڈ",
    "Uganda": "یوگنڈا",
    "United Arab Emirates": "متحدہ عرب امارات",
    "United States of America": "ریاستہائے متحدہ امریکہ",
    "Uzbekistan": "ازبکستان",
    "Vanuatu": "وانواتو",
    "West Indies": "ویسٹ انڈیز",
    "Zambia": "زیمبیا",
    "Zimbabwe": "زمبابوے"
});

// Exact match first; then case/spacing/punctuation-insensitive alias match.
function normalizeIlmiName(value) {
    // Feed fixture labels sometimes append league tags such as "(NPL)" to team names.
    // Strip known competition tags before resolving captain/Urdu mappings.
    const clean = String(value || "").trim().replace(/\s*\((?:NPL|IPL|PSL|BBL|WBBL|BPL|CPL|WCPL|LPL|ILT20|SA20|MLC|WPL|T10|The Hundred)\)\s*$/i, "");
    return clean.toLowerCase().replace(/&/g, "and").replace(/[^a-z0-9]/g, "");
}
// Dataset-wide Urdu fallback for every Cricsheet international/major-league name.
const ilmiWordUrdu = {
    "the":"دی","and":"اور","of":"آف","international":"انٹرنیشنل","national":"نیشنل",
    "cricket":"کرکٹ","stadium":"اسٹیڈیم","ground":"گراؤنڈ","oval":"اوول","park":"پارک",
    "field":"فیلڈ","centre":"سینٹر","center":"سینٹر","sports":"اسپورٹس","sportspark":"اسپورٹس پارک",
    "club":"کلب","university":"یونیورسٹی","academy":"اکیڈمی","arena":"ایرینا","council":"کونسل",
    "super":"سپر","kings":"کنگز","king":"کنگ","queens":"کوئنز","knight":"نائٹ","riders":"رائیڈرز",
    "royals":"رائلز","royal":"رائل","warriors":"وارئیرز","strikers":"اسٹرائیکرز","heat":"ہیٹ",
    "stars":"اسٹارز","thunder":"تھنڈر","sixers":"سکسرز","scorchers":"اسکارچرز","hurricanes":"ہریکینز",
    "renegades":"رینیگیڈز","capitals":"کیپیٹلز","titans":"ٹائٹنز","challengers":"چیلنجرز",
    "falcons":"فالکنز","tigers":"ٹائیگرز","lions":"لائنز","eagles":"ایگلز","phoenix":"فینکس",
    "fire":"فائر","spirit":"اسپرٹ","brave":"بریو","rockets":"راکٹس","invincibles":"اِنونسبلز",
    "women":"ویمن","men":"مین","city":"سٹی","bay":"بے","mount":"ماؤنٹ","new":"نیو","old":"اولڈ",
    "abu":"ابو","dhabi":"دبئی","dubai":"دبئی","karachi":"کراچی","lahore":"لاہور","islamabad":"اسلام آباد",
    "peshawar":"پشاور","quetta":"کوئٹہ","multan":"ملتان","mumbai":"ممبئی","chennai":"چنئی",
    "kolkata":"کولکتہ","delhi":"دہلی","bengaluru":"بنگلورو","hyderabad":"حیدرآباد","jaipur":"جے پور",
    "adelaide":"ایڈیلیڈ","brisbane":"برسبین","melbourne":"میلبرن","sydney":"سڈنی","perth":"پرتھ",
    "hobart":"ہوبارٹ","london":"لندن","birmingham":"برمنگھم","manchester":"مانچسٹر","cardiff":"کارڈف",
    "auckland":"آکلینڈ","wellington":"ویلنگٹن","canterbury":"کینٹربری","otago":"اوٹاگو","kandy":"کینڈی",
    "colombo":"کولمبو","galle":"گال","dambulla":"دمبولا","jaffna":"جافنا","cape":"کیپ","town":"ٹاؤن",
    "durban":"ڈربن","pretoria":"پریٹوریا","paarl":"پارل","joburg":"جوبرگ","washington":"واشنگٹن",
    "texas":"ٹیکساس","seattle":"سیٹل","california":"کیلیفورنیا","san":"سان","francisco":"فرانسسکو",
    "los":"لاس","angeles":"اینجلس","nepal":"نیپال","kathmandu":"کھٹمنڈو","pokhara":"پکھرا",
    "biratnagar":"بیرات نگر","lumbini":"لمبینی","janakpur":"جنک پور","ranchi":"رانچی",
    ...{"adelaide":"ایڈیلیڈ","abu":"ابو","dhabi":"ظہبی","antigua":"انٹیگوا","hawksbills":"ہاکس بلز","barbados":"بارباڈوس","barisal":"باریسال","birmingham":"برمنگھم","brisbane":"برسبین","cape":"کیپ","town":"ٹاؤن","chattogram":"چٹگرام","chittagong":"چٹاگانگ","chennai":"چنئی","chitwan":"چتوان","colombo":"کولمبو","comilla":"کومیلا","cumilla":"کومیلا","dambulla":"دمبولا","deccan":"دکن","delhi":"دہلی","desert":"ڈیزرٹ","dhaka":"ڈھاکہ","dubai":"دبئی","dublin":"ڈبلن","durban":"ڈربن","durbar":"دربار","durdanto":"درونتو","duronto":"درونتو","edinburgh":"ایڈنبرا","fortune":"فارچون","galle":"گال","gujarat":"گجرات","gulf":"گلف","guyana":"گیانا","hobart":"ہوبارٹ","hyderabad":"حیدرآباد","islamabad":"اسلام آباد","jaffna":"جافنا","jamaica":"جمیکا","janakpur":"جنک پور","joburg":"جوبرگ","jozi":"جوزی","kandy":"کینڈی","karachi":"کراچی","karnali":"کرنالی","kathmandu":"کھٹمنڈو","khulna":"کھلنا","kolkata":"کولکتہ","lahore":"لاہور","london":"لندن","lucknow":"لکھنؤ","lumbini":"لمبنی","manchester":"مانچسٹر","melbourne":"میلبرن","minister":"منسٹر","multan":"ملتان","mumbai":"ممبئی","nelson":"نیلسن","noakhali":"نوکھالی","northern":"ناردرن","oval":"اوول","paarl":"پارل","perth":"پرتھ","peshawar":"پشاور","pokhara":"پوکھرا","pretoria":"پریٹوریا","pune":"پونے","punjab":"پنجاب","quetta":"کوئٹہ","rajasthan":"راجستھان","rajshahi":"راجشاہی","rangpur":"رنگپور","rawalpindiz":"راولپنڈیز","rising":"رائزنگ","rotterdam":"روٹرڈیم","san":"سان","francisco":"فرانسسکو","seattle":"سیئٹل","sharjah":"شارجہ","sud ur":"سدر","sudur":"سدر","paschim":"پشچم","sunrisers":"سن رائزرز","sylhet":"سلهٹ","texas":"ٹیکساس","tornadoes":"ٹورنیڈوز","trent":"ٹرینٹ","trinidad":"ٹرینیڈاڈ","tshwane":"تشوانے","warriors":"وارئیرز","washington":"واشنگٹن","welsh":"ویلش","phoenix":"فینکس","spirit":"اسپرٹ","brave":"بریو","rockets":"راکٹس","invincibles":"اِنونسبلز","giants":"جائنٹس","royals":"رائلز","qalandars":"قلندرز","sultans":"سلطانز","zalmi":"زلمی","gladiators":"گلیڈی ایٹرز","scorchers":"اسکارچرز","hurricanes":"ہریکینز","renegades":"رینیگیڈز","sixers":"سکسرز","strikers":"اسٹرائیکرز","knight":"نائٹ","riders":"رائیڈرز","kings":"کنگز","capitals":"کیپیٹلز","titans":"ٹائٹنز","challengers":"چیلنجرز","warriorz":"وارئیرز","vipers":"وائپرز","unicorns":"یونی کورنز","orcas":"اورکاز","falcons":"فالکنز","sapphires":"سیفائرز","empress":"ایمپریس","supergiants":"سپر جائنٹس","super":"سپر","blitz":"بلٹز","heat":"ہیٹ","stars":"اسٹارز","thunder":"تھنڈر","originals":"اوریجنلز","fire":"فائر","warrior":"وارئیر"}
};
const ilmiCaptainWordUrdu = {
    "the":"دی","and":"اور","of":"آف","international":"انٹرنیشنل","national":"نیشنل",
    "cricket":"کرکٹ","stadium":"اسٹیڈیم","ground":"گراؤنڈ","oval":"اوول","park":"پارک",
    "field":"فیلڈ","centre":"سینٹر","center":"سینٹر","sports":"اسپورٹس","sportspark":"اسپورٹس پارک",
    "club":"کلب","university":"یونیورسٹی","academy":"اکیڈمی","arena":"ایرینا","council":"کونسل",
    "super":"سپر","kings":"کنگز","king":"کنگ","queens":"کوئنز","knight":"نائٹ","riders":"رائیڈرز",
    "royals":"رائلز","royal":"رائل","warriors":"وارئیرز","strikers":"اسٹرائیکرز","heat":"ہیٹ",
    "stars":"اسٹارز","thunder":"تھنڈر","sixers":"سکسرز","scorchers":"اسکارچرز","hurricanes":"ہریکینز",
    "renegades":"رینیگیڈز","capitals":"کیپیٹلز","titans":"ٹائٹنز","challengers":"چیلنجرز",
    "falcons":"فالکنز","tigers":"ٹائیگرز","lions":"لائنز","eagles":"ایگلز","phoenix":"فینکس",
    "fire":"فائر","spirit":"اسپرٹ","brave":"بریو","rockets":"راکٹس","invincibles":"اِنونسبلز",
    "women":"ویمن","men":"مین","city":"سٹی","bay":"بے","mount":"ماؤنٹ","new":"نیو","old":"اولڈ",
    "abu":"ابو","dhabi":"دبئی","dubai":"دبئی","karachi":"کراچی","lahore":"لاہور","islamabad":"اسلام آباد",
    "peshawar":"پشاور","quetta":"کوئٹہ","multan":"ملتان","mumbai":"ممبئی","chennai":"چنئی",
    "kolkata":"کولکتہ","delhi":"دہلی","bengaluru":"بنگلورو","hyderabad":"حیدرآباد","jaipur":"جے پور",
    "adelaide":"ایڈیلیڈ","brisbane":"برسبین","melbourne":"میلبرن","sydney":"سڈنی","perth":"پرتھ",
    "hobart":"ہوبارٹ","london":"لندن","birmingham":"برمنگھم","manchester":"مانچسٹر","cardiff":"کارڈف",
    "auckland":"آکلینڈ","wellington":"ویلنگٹن","canterbury":"کینٹربری","otago":"اوٹاگو","kandy":"کینڈی",
    "colombo":"کولمبو","galle":"گال","dambulla":"دمبولا","jaffna":"جافنا","cape":"کیپ","town":"ٹاؤن",
    "durban":"ڈربن","pretoria":"پریٹوریا","paarl":"پارل","joburg":"جوبرگ","washington":"واشنگٹن",
    "texas":"ٹیکساس","seattle":"سیٹل","california":"کیلیفورنیا","san":"سان","francisco":"فرانسسکو",
    "los":"لاس","angeles":"اینجلس","nepal":"نیپال","kathmandu":"کھٹمنڈو","pokhara":"پکھرا",
    "biratnagar":"بیرات نگر","lumbini":"لمبینی","janakpur":"جنک پور","ranchi":"رانچی"
};
function transliterateIlmiCaptainWord(word) {
    const w = String(word || "").toLowerCase();
    if (ilmiCaptainWordUrdu[w]) return ilmiCaptainWordUrdu[w];
    const clusters = {"tch":"چ","sh":"ش","ch":"چ","kh":"خ","gh":"غ","ph":"ف","th":"تھ","dh":"دھ","zh":"ژ","oo":"و","ee":"ی","aa":"ا","ai":"ے","au":"او","ou":"او","ng":"نگ","ck":"ک","qu":"کو","wh":"و"};
    const letters = {a:"ا",b:"ب",c:"ک",d:"ڈ",e:"ے",f:"ف",g:"گ",h:"ہ",i:"ی",j:"ج",k:"ک",l:"ل",m:"م",n:"ن",o:"و",p:"پ",q:"ق",r:"ر",s:"س",t:"ٹ",u:"و",v:"و",w:"و",x:"کس",y:"ی",z:"ز"};
    let out="";
    for (let i=0;i<w.length;) {
        let matched=false;
        for (const n of [3,2]) { const part=w.slice(i,i+n); if (clusters[part]) { out+=clusters[part]; i+=n; matched=true; break; } }
        if (matched) continue;
        out+=letters[w[i]] || w[i]; i++;
    }
    return out;
}

// --- USER-EDITABLE URDU CAPTAIN OVERRIDES (Ilmi Prediction only) ---
function getIlmiCaptainOverride(teamName) {
    try { const saved = JSON.parse(localStorage.getItem("ilmi_urdu_captain_overrides_v1") || "{}"); return String(saved[normalizeIlmiName(teamName)] || "").trim(); }
    catch (e) { return ""; }
}
function saveIlmiCaptainOverride(teamName, inputId) {
    const value = String(document.getElementById(inputId)?.value || "").trim();
    if (!value || /[A-Za-z]/.test(value) || !/[\u0600-\u06FF]/.test(value)) { alert("Captain ka naam sirf Urdu mein likhein."); return; }
    try { const saved = JSON.parse(localStorage.getItem("ilmi_urdu_captain_overrides_v1") || "{}"); saved[normalizeIlmiName(teamName)] = value; localStorage.setItem("ilmi_urdu_captain_overrides_v1", JSON.stringify(saved)); alert("Urdu captain name save ho gaya. Match band karke dobara kholein."); }
    catch (e) { alert("Captain name save nahi ho saka."); }
}
function resetIlmiCaptainOverride(teamName) {
    try { const saved = JSON.parse(localStorage.getItem("ilmi_urdu_captain_overrides_v1") || "{}"); delete saved[normalizeIlmiName(teamName)]; localStorage.setItem("ilmi_urdu_captain_overrides_v1", JSON.stringify(saved)); alert("Manual Urdu correction reset ho gayi. Match dobara kholein."); }
    catch (e) { alert("Correction reset nahi ho saki."); }
}
function renderIlmiCaptainEditor(team1, team2, value1 = "", value2 = "") {
    const urduTeam1 = getUrduTeamName(team1) || team1, urduTeam2 = getUrduTeamName(team2) || team2;
    const safe1 = String(value1 || "").replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
    const safe2 = String(value2 || "").replace(/&/g,"&amp;").replace(/"/g,"&quot;").replace(/</g,"&lt;").replace(/>/g,"&gt;");
    const esc1 = String(team1).replace(/'/g,"\\'"), esc2 = String(team2).replace(/'/g,"\\'");
    return '<details style="margin-top:14px;padding:10px;border:1px solid #475569;border-radius:8px;background:#0f172a;"><summary style="cursor:pointer;color:#e2e8f0;font-weight:bold;">✍️ کپتان کا اردو نام درست کریں</summary><p style="font-size:11px;color:#94a3b8;">صرف اردو میں نام لکھیں۔ یہ تبدیلی صرف Ilmi Prediction کے لیے اس browser میں محفوظ ہوگی۔</p>' +
    '<label style="display:block;color:#00ffcc;margin:8px 0 4px;">'+urduTeam1+' — کپتان</label><input id="ilmiCaptainUrdu1" dir="rtl" lang="ur" value="'+safe1+'" placeholder="کپتان کا نام اردو میں" style="width:100%;box-sizing:border-box;padding:9px;border-radius:6px;background:#1e293b;color:white;font-size:16px;">' +
    '<div style="display:flex;gap:8px;margin:7px 0 12px;"><button onclick="saveIlmiCaptainOverride(\''+esc1+'\',\'ilmiCaptainUrdu1\')" style="flex:1;padding:8px;background:#0d9488;color:white;border:0;border-radius:5px;">محفوظ کریں</button><button onclick="resetIlmiCaptainOverride(\''+esc1+'\')" style="padding:8px;background:#475569;color:white;border:0;border-radius:5px;">ری سیٹ</button></div>' +
    '<label style="display:block;color:#ff4d4d;margin:8px 0 4px;">'+urduTeam2+' — کپتان</label><input id="ilmiCaptainUrdu2" dir="rtl" lang="ur" value="'+safe2+'" placeholder="کپتان کا نام اردو میں" style="width:100%;box-sizing:border-box;padding:9px;border-radius:6px;background:#1e293b;color:white;font-size:16px;">' +
    '<div style="display:flex;gap:8px;margin:7px 0 0;"><button onclick="saveIlmiCaptainOverride(\''+esc2+'\',\'ilmiCaptainUrdu2\')" style="flex:1;padding:8px;background:#0d9488;color:white;border:0;border-radius:5px;">محفوظ کریں</button><button onclick="resetIlmiCaptainOverride(\''+esc2+'\')" style="padding:8px;background:#475569;color:white;border:0;border-radius:5px;">ری سیٹ</button></div></details>';
}

function transliterateIlmiCaptainName(value) {
    return String(value || "").trim().split(/([\s,.'’()&/-]+)/).map(part => {
        if (!part || /^[\s,.'’()&/-]+$/.test(part)) return part;
        return transliterateIlmiCaptainWord(part);
    }).join("");
}
function transliterateIlmiWord(word) {
    const w = String(word || "").toLowerCase();
    if (ilmiWordUrdu[w]) return ilmiWordUrdu[w];
    const clusters = {"tch":"چ","sh":"ش","ch":"چ","kh":"خ","gh":"غ","ph":"ف","th":"تھ","dh":"دھ","zh":"ژ","oo":"و","ee":"ی","aa":"ا","ai":"ے","au":"او","ou":"او","ng":"نگ","ck":"ک","qu":"کو","wh":"و"};
    const letters = {a:"ا",b:"ب",c:"ک",d:"ڈ",e:"ے",f:"ف",g:"گ",h:"ہ",i:"ی",j:"ج",k:"ک",l:"ل",m:"م",n:"ن",o:"و",p:"پ",q:"ق",r:"ر",s:"س",t:"ٹ",u:"و",v:"و",w:"و",x:"کس",y:"ی",z:"ز"};
    let out="";
    for (let i=0;i<w.length;) {
        let matched=false;
        for (const n of [3,2]) { const part=w.slice(i,i+n); if (clusters[part]) { out+=clusters[part]; i+=n; matched=true; break; } }
        if (matched) continue;
        out+=letters[w[i]] || w[i]; i++;
    }
    return out;
}
function transliterateIlmiName(value) {
    return String(value || "").trim().split(/([\s,.'’()&/-]+)/).map(part => {
        if (!part || /^[\s,.'’()&/-]+$/.test(part)) return part;
        return transliterateIlmiWord(part);
    }).join("");
}

function getUrduTeamName(value) {
    const raw = String(value || "").trim();
    const canonical = canonicalCricketTeamName(raw) || raw;
    if (urduTeams[canonical]) return urduTeams[canonical];
    if (urduTeams[raw]) return urduTeams[raw];
    const normalized = normalizeIlmiName(canonical);
    const key = Object.keys(urduTeams).find(k => normalizeIlmiName(k) === normalized);
    if (key) return urduTeams[key];
    if (/\s+women$/i.test(canonical)) {
        const base = canonical.replace(/\s+women$/i, "").trim();
        if (urduTeams[base]) return urduTeams[base] + " ویمن";
    }
    return "";
}

// --- CURRENT INTERNATIONAL / LEAGUE VENUES (API venue name -> Urdu) ---
const urduVenues = {
    "Tribhuvan University International Cricket Ground": "تری بھون یونیورسٹی انٹرنیشنل کرکٹ گراؤنڈ",
    "Rawalpindi Cricket Stadium": "راولپنڈی کرکٹ اسٹیڈیم",
    "LC de Villiers Oval": "ایل سی ڈی ویلیئرز اوول",
    "Tuks Cricket Oval": "ٹکس کرکٹ اوول",
    "Willowmoore Park": "ولو مور پارک",
    "Sahara Willowmoore Park": "سہارا ولو مور پارک",
    "North Sydney Oval": "نارتھ سڈنی اوول",
    "Entebbe Cricket Oval": "اینٹبے کرکٹ اوول",

    "TU International Cricket Ground": "ٹی یو انٹرنیشنل کرکٹ گراؤنڈ",
    "TU Cricket Ground": "ٹی یو کرکٹ گراؤنڈ",
    "Kirtipur Cricket Ground": "کیرتی پور کرکٹ گراؤنڈ",
    "Narendra Modi Stadium": "نریندر مودی اسٹیڈیم",
    "M. A. Chidambaram Stadium": "ایم اے چدمبرم اسٹیڈیم",
    "MA Chidambaram Stadium": "ایم اے چدمبرم اسٹیڈیم",
    "Eden Gardens": "ایڈن گارڈنز",
    "Wankhede Stadium": "وانکھیڑے اسٹیڈیم",
    "Arun Jaitley Stadium": "ارون جیٹلی اسٹیڈیم",
    "Bharat Ratna Shri Atal Bihari Vajpayee Ekana Cricket Stadium": "اِکانا کرکٹ اسٹیڈیم",
    "Ekana Cricket Stadium": "اِکانا کرکٹ اسٹیڈیم",
    "Sawai Mansingh Stadium": "سوائی مان سنگھ اسٹیڈیم",
    "M. Chinnaswamy Stadium": "ایم چناسوامی اسٹیڈیم",
    "M Chinnaswamy Stadium": "ایم چناسوامی اسٹیڈیم",
    "Rajiv Gandhi International Cricket Stadium": "راجیو گاندھی انٹرنیشنل کرکٹ اسٹیڈیم",
    "Himachal Pradesh Cricket Association Stadium": "ہماچل پردیش کرکٹ ایسوسی ایشن اسٹیڈیم",
    "PCA New Cricket Stadium": "پی سی اے نیو کرکٹ اسٹیڈیم",
    "Punjab Cricket Association IS Bindra Stadium": "پی سی اے آئی ایس بندرا اسٹیڈیم",
    "Shaheed Veer Narayan Singh International Cricket Stadium": "شہید ویر نارائن سنگھ اسٹیڈیم",
    "ACA Stadium": "اے سی اے اسٹیڈیم",
    "Barsapara Cricket Stadium": "برساپارا کرکٹ اسٹیڈیم",
    "Hagley Oval": "ہیگلے اوول",
    "Eden Park": "ایڈن پارک",
    "Basin Reserve": "بیسن ریزرو",
    "Bay Oval": "بے اوول",
    "Seddon Park": "سیڈن پارک",
    "Sky Stadium": "اسکائی اسٹیڈیم",
    "Melbourne Cricket Ground": "میلبرن کرکٹ گراؤنڈ",
    "MCG": "میلبرن کرکٹ گراؤنڈ",
    "Sydney Cricket Ground": "سڈنی کرکٹ گراؤنڈ",
    "SCG": "سڈنی کرکٹ گراؤنڈ",
    "Adelaide Oval": "ایڈیلیڈ اوول",
    "Perth Stadium": "پرتھ اسٹیڈیم",
    "Optus Stadium": "آپٹس اسٹیڈیم",
    "The Gabba": "دی گابا",
    "Brisbane Cricket Ground": "برسبین کرکٹ گراؤنڈ",
    "Bellerive Oval": "بیلیریو اوول",
    "Hobart": "ہوبارٹ کرکٹ گراؤنڈ",
    "Manuka Oval": "مانوکا اوول",
    "Carrara Oval": "کارارا اوول",
    "Gaddafi Stadium": "قذافی اسٹیڈیم",
    "National Stadium": "نیشنل اسٹیڈیم کراچی",
    "National Bank Cricket Arena": "نیشنل بینک کرکٹ ایرینا",
    "Rawalpindi Cricket Stadium": "راولپنڈی کرکٹ اسٹیڈیم",
    "Multan Cricket Stadium": "ملتان کرکٹ اسٹیڈیم",
    "Arbab Niaz Stadium": "ارباب نیاز اسٹیڈیم",
    "Bugti Stadium": "بگٹی اسٹیڈیم",
    "Rangiri Dambulla International Stadium": "رنگیری دمبولا انٹرنیشنل اسٹیڈیم",
    "R. Premadasa Stadium": "آر پریماداسا اسٹیڈیم",
    "Pallekele International Cricket Stadium": "پالی کیلے انٹرنیشنل کرکٹ اسٹیڈیم",
    "Galle International Stadium": "گال انٹرنیشنل اسٹیڈیم",
    "Shere Bangla National Stadium": "شیر بنگلہ نیشنل اسٹیڈیم",
    "Zahur Ahmed Chowdhury Stadium": "ظہور احمد چوہدری اسٹیڈیم",
    "Sylhet International Cricket Stadium": "سلہٹ انٹرنیشنل کرکٹ اسٹیڈیم",
    "Dubai International Cricket Stadium": "دبئی انٹرنیشنل کرکٹ اسٹیڈیم",
    "Sharjah Cricket Stadium": "شارجہ کرکٹ اسٹیڈیم",
    "Sheikh Zayed Cricket Stadium": "شیخ زاید کرکٹ اسٹیڈیم",
    "Zayed Cricket Stadium": "زاید کرکٹ اسٹیڈیم",
    "Sheikh Zayed Stadium": "شیخ زاید کرکٹ اسٹیڈیم",
    "Zayed Sports City Cricket Stadium": "زاید اسپورٹس سٹی کرکٹ اسٹیڈیم",
    "Abu Dhabi Cricket Stadium": "ابو ظہبی کرکٹ اسٹیڈیم",
    "Kensington Oval": "کینسنگٹن اوول",
    "Brian Lara Cricket Academy": "برائن لارا کرکٹ اکیڈمی",
    "Sir Vivian Richards Stadium": "سر ویوین رچرڈز اسٹیڈیم",
    "Providence Stadium": "پروویڈنس اسٹیڈیم",
    "Sabina Park": "سبینا پارک",
    "Queen's Park Oval": "کوئنز پارک اوول",
    "National Cricket Stadium": "نیشنل کرکٹ اسٹیڈیم",
    "Wanderers Stadium": "وانڈررز اسٹیڈیم",
    "Newlands": "نیو لینڈز",
    "Kingsmead": "کنگزمیڈ",
    "SuperSport Park": "سپر اسپورٹ پارک",
    "St George's Park": "سینٹ جارجز پارک",
    "Lord's": "لارڈز",
    "The Oval": "دی اوول",
    "Edgbaston": "ایجبسٹن",
    "Old Trafford": "اولڈ ٹریفورڈ",
    "Headingley": "ہیڈنگلے",
    "Trent Bridge": "ٹرینٹ برج",
    "Rose Bowl": "روز باؤل",
    "Sophia Gardens": "سوفیا گارڈنز",
    "Bristol County Ground": "برسٹل کاؤنٹی گراؤنڈ",
    "County Ground": "کاؤنٹی گراؤنڈ",
    "Riverside Ground": "ریور سائیڈ گراؤنڈ",
    "The Rose Bowl": "روز باؤل",
    "Harare Sports Club": "ہرارے اسپورٹس کلب",
    "Queens Sports Club": "کوئنز اسپورٹس کلب",
    "Kigali": "کیگالی کرکٹ گراؤنڈ",
    "Wanderers Cricket Ground": "وانڈررز کرکٹ گراؤنڈ",
    "Junction Oval": "جنکشن اوول",
    "CitiPower Centre": "سٹی پاور سینٹر",
    "Karen Rolton Oval": "کیرن رولٹن اوول",
    "Allan Border Field": "ایلن بارڈر فیلڈ",
    "North Sydney Oval": "نارتھ سڈنی اوول",
    "Drummoyne Oval": "ڈروموئن اوول",
    "WACA Ground": "واکا گراؤنڈ",
    "Ninja Stadium": "ننجا اسٹیڈیم",
    "Hurstville Oval": "ہرسٹ وِل اوول",
    "Blacktown International Sportspark": "بلیک ٹاؤن انٹرنیشنل اسپورٹس پارک",
    "Great Barrier Reef Arena": "گریٹ بیریئر ریف ایرینا",
    "Riverway Stadium": "ریور وے اسٹیڈیم"
};
function getUrduVenueName(value) {
    const raw = String(value || "").trim();
    if (!raw) return "";
    if (urduVenues[raw]) return urduVenues[raw];
    const key = Object.keys(urduVenues).find(k => normalizeIlmiName(k) === normalizeIlmiName(raw));
    // Unknown venue labels are transliterated; geographic verification remains strict.
    return key ? urduVenues[key] : transliterateIlmiName(raw);
}

// --- CAPTAINS DICTIONARY (Urdu spellings for international captains) ---
const urduCaptains = {
    "Rahmat Shah": "رحمت شاہ",
    "Rahmanullah Gurbaz": "رحمٰن اللہ گرباز",
    "Ibrahim Zadran": "ابراہیم زدران",
    "Pat Cummins": "پیٹ کمنز",
    "Mitchell Marsh": "مچل مارش",
    "Najmul Hossain Shanto": "نجمل حسین شانتو",
    "Mehidy Hasan Miraz": "مہدی حسن میراز",
    "Litton Das": "لٹن داس",
    "Tawhid Hridoy": "توحید ہردوئے",
    "Joe Root": "جو روٹ",
    "Harry Brook": "ہیری بروک",
    "Jacob Bethell": "جیکب بیتھل",
    "Shubman Gill": "شبمن گل",
    "Shreyas Iyer": "شریاس ائیر",
    "Andrew Balbirnie": "اینڈریو بالبرنی",
    "Paul Stirling": "پال اسٹرلنگ",
    "Lorcan Tucker": "لورکن ٹکر",
    "Tom Latham": "ٹام لیتھم",
    "Mitchell Santner": "مچل سینٹنر",
    "Babar Azam": "بابر اعظم",
    "Shaheen Afridi": "شاہین آفریدی",
    "Sahibzada Farhan": "صاحبزادہ فرحان",
    "Temba Bavuma": "ٹیمبا باووما",
    "Aiden Markram": "ایڈن مارکرم",
    "Kusal Mendis": "کوشل مینڈس",
    "Dasun Shanaka": "داسن شناکا",
    "Roston Chase": "روسٹن چیز",
    "Shai Hope": "شائی ہوپ",
    "Richard Ngarava": "رچرڈ نگاروا",
    "Sikandar Raza": "سکندر رضا",
    "Sandeep Lamichhane": "سندیپ لامیچھانے",
    "Kushal Malla": "کشل ملا",
    "Harmeet Singh": "ہرمیت سنگھ",
    "Sompal Kami": "سومپال کامی",
    "Karan KC": "کرن کے سی",
    "Rohit Paudel": "روہت پاوڈیل",
    "Kushal Bhurtel": "کشل بھرتیل",
    "Dipendra Singh Airee": "دیپیندر سنگھ آئری",
    "Vinayak Shukla": "ونائیک شکلا",
    "Muhammad Waseem": "محمد وسیم",
    "Ruturaj Gaikwad": "رتوراج گائیکواڑ",
    "Axar Patel": "اکشر پٹیل",
    "Shubman Gill": "شبمن گل",
    "Ajinkya Rahane": "اجنکیا رہانے",
    "Rishabh Pant": "رشبھ پنت",
    "Hardik Pandya": "ہارڈک پانڈیا",
    "Shreyas Iyer": "شریاس ائیر",
    "Riyan Parag": "ریان پراگ",
    "Rajat Patidar": "رجت پاٹیدار",
    "Ishan Kishan": "ایشان کشن",
    "Shaheen Shah Afridi": "شاہین شاہ آفریدی",
    "Shadab Khan": "شاداب خان",
    "Heinrich Klaasen": "ہینرک کلاسن",
    "Sam Billings": "سام بلنگز",
    "Nicholas Pooran": "نکولس پورن",
    "Jason Holder": "جیسن ہولڈر",
    "Sikandar Raza": "سکندر رضا",
    "Babar Azam": "بابر اعظم",
    "Mohammad Rizwan": "محمد رضوان",
    "Saud Shakeel": "سعود شکیل",
    "Ashton Turner": "ایشٹن ٹرنر",
    "Marnus Labuschagne": "مارنس لبوشین",
    "David Warner": "ڈیوڈ وارنر",
    "Glenn Maxwell": "گلین میکسویل",
    "Nicholas Pooran": "نکولس پورن",
    "Matt Short": "میٹ شارٹ",
    "Faf du Plessis": "فَف ڈو پلیسی",
    "Sikandar Raza": "سکندر رضا",
    "Jason Holder": "جیسن ہولڈر",
    "Rashid Khan": "راشد خان",
    "David Miller": "ڈیوڈ ملر",
    "Keshav Maharaj": "کیشو مہاراج",
    "Tristan Stubbs": "ٹرسٹن اسٹبس",
    "Sam Curran": "سام کرن",
    "Sam Billings": "سام بلنگز",
    "Phil Salt": "فل سالٹ",
    "Jacob Bethell": "جیکب بیتھل",
    "Tahlia McGrath": "تالیہ میک گرا",
    "Georgia Redmayne": "جارجیا ریڈمین",
    "Nicola Carey": "نکولا کیری",
    "Sophie Molineux": "سوفی مولینیو",
    "Meg Lanning": "میگ لیننگ",
    "Sophie Devine": "سوفی ڈیوائن",
    "Beth Mooney": "بیتھ مونی",
    "Ashleigh Gardner": "ایشلی گارڈنر",
    "Phoebe Litchfield": "فوبی لچفیلڈ",
    "Imran Tahir": "عمران طاہر",
    "Roston Chase": "روسٹن چیز",
    "Moeen Ali": "معین علی",
    "Chris Green": "کرس گرین",
    "Rovman Powell": "روومین پاول",
    "Matt Short": "میٹ شارٹ",
    "Nathan Ellis": "نیتھن ایلس",
    "Will Sutherland": "ول سدرلینڈ",
    "Marcus Stoinis": "مارکس اسٹوئنس",
    "Najmul Hossain Shanto": "نجمل حسین شانتو",
    "Mahedi Hasan": "مہدی حسن",
    "Mehidy Hasan Miraz": "مہدی حسن میراز",
    "Nurul Hasan Sohan": "نور الحسن سوہان",
    "Mohammad Mithun": "محمد متھن",
    "Haider Ali": "حیدر علی",
    "Azmatullah Omarzai": "عظمت اللہ عمرزئی",
    "Kieron Pollard": "کیرون پولارڈ",
    "Fakhar Zaman": "فخر زمان",
    "Smriti Mandhana": "اسمرتی مندھانا",
    "Fatima Sana": "فاطمہ ثنا",
    "Esha Oza": "ایشا اوزا",
    "Harpreet Singh": "ہربریت سنگھ"
};

// --- TEAM TO CAPTAIN MAPPING ---
// Default captain is the T20I captain (or latest documented captain where T20I
// captaincy is not listed). Format-specific values are selected below.
const teamCaptains = {
    "Afghanistan": "Ibrahim Zadran",
    "Australia": "Mitchell Marsh",
    "Bangladesh": "Litton Das",
    "England": "Jacob Bethell",
    "India": "Shreyas Iyer",
    "Ireland": "Lorcan Tucker",
    "New Zealand": "Mitchell Santner",
    "Pakistan": "Sahibzada Farhan",
    "South Africa": "Aiden Markram",
    "Sri Lanka": "Dasun Shanaka",
    "West Indies": "Shai Hope",
    "Zimbabwe": "Sikandar Raza",
    "United Arab Emirates": "Muhammad Waseem",
    "UAE": "Muhammad Waseem",
    "Oman": "Vinayak Shukla",
    // DP World ILT20 Season 5 captains (2026-27)
    "Abu Dhabi Knight Riders": "Jason Holder",
    "Desert Vipers": "Shadab Khan",
    "Dubai Capitals": "Sam Billings",
    "Gulf Giants": "Heinrich Klaasen",
    "MI Emirates": "Nicholas Pooran",
    "Sharjah Warriorz": "Sikandar Raza",
    "Biratnagar Kings": "Sandeep Lamichhane",
    "Chitwan Rhinos": "Kushal Malla",
    "Janakpur Bolts": "Harmeet Singh",
    "Karnali Yaks": "Sompal Kami",
    "Kathmandu Gorkhas": "Karan KC",
    "Kathmandu Gurkhas": "Karan KC",
    "Lumbini Lions": "Rohit Paudel",
    "Pokhara Avengers": "Kushal Bhurtel",
    "Sudurpaschim Royals": "Dipendra Singh Airee",
    "Sudur Paschim Royals": "Dipendra Singh Airee",
    // Caribbean Premier League 2026
    "Trinbago Knight Riders": "Nicholas Pooran",
    "Guyana Amazon Warriors": "Imran Tahir",
    "St Lucia Kings": "Roston Chase",
    "Saint Lucia Kings": "Roston Chase",
    "St Kitts & Nevis Patriots": "Jason Holder",
    "Antigua & Barbuda Falcons": "Moeen Ali",
    "Barbados Tridents": "Chris Green",
    "Jamaica Kingsmen": "Rovman Powell",
    // Big Bash League 2026-27: only publicly confirmed captains
    "Adelaide Strikers": "Matt Short",
    "Hobart Hurricanes": "Nathan Ellis",
    "Melbourne Renegades": "Will Sutherland",
    "Melbourne Stars": "Marcus Stoinis",
    "Perth Scorchers": "Ashton Turner",
    // Bangladesh Premier League 2026
    "Rajshahi Warriors": "Najmul Hossain Shanto",
    "Chattogram Royals": "Mahedi Hasan",
    "Sylhet Titans": "Mehidy Hasan Miraz",
    "Rangpur Riders": "Nurul Hasan Sohan",
    "Dhaka Capitals": "Mohammad Mithun",
    "Noakhali Express": "Haider Ali",
    // Afghanistan Premier League 2026
    "Akcel United Kabul": "Azmatullah Omarzai",
    "Balkh Zwanan": "Ibrahim Zadran",
    "Kandahar Warriors": "Rashid Khan",
    "Nangarhar Cosmic": "Rahmat Shah",
    "Paktia": "Rahmanullah Gurbaz",
    // Abu Dhabi T10 2026: captains announced by the official tournament
    "UAE Bulls": "Kieron Pollard",
    "Yas Lions": "Jason Holder",
    "Royal Desert Champions": "Nicholas Pooran",
    "Emirates Eagles": "Rovman Powell",
    "United Tigers": "Fakhar Zaman",
    "Arabian Aces": "Moeen Ali",
    "Chennai Super Kings": "Ruturaj Gaikwad",
    "Delhi Capitals": "Axar Patel",
    "Gujarat Titans": "Shubman Gill",
    "Kolkata Knight Riders": "Ajinkya Rahane",
    "Lucknow Super Giants": "Rishabh Pant",
    "Mumbai Indians": "Hardik Pandya",
    "Punjab Kings": "Shreyas Iyer",
    "Rajasthan Royals": "Riyan Parag",
    "Royal Challengers Bengaluru": "Rajat Patidar",
    "Royal Challengers Bangalore": "Rajat Patidar",
    "Sunrisers Hyderabad": "Ishan Kishan",
    "Lahore Qalandars": "Shaheen Shah Afridi",
    "Karachi Kings": "David Warner",
    "Islamabad United": "Shadab Khan",
    "Peshawar Zalmi": "Babar Azam",
    "Quetta Gladiators": "Saud Shakeel",
    "Multan Sultans": "Ashton Turner",
    "Hyderabad Kingsmen": "Marnus Labuschagne",
    "Pindiz": "Mohammad Rizwan",
    "Durban's Super Giants": "Aiden Markram",
    "Joburg Super Kings": "Faf du Plessis",
    "MI Cape Town": "Rashid Khan",
    "Paarl Royals": "David Miller",
    "Pretoria Capitals": "Keshav Maharaj",
    "Sunrisers Eastern Cape": "Tristan Stubbs",
    "MI New York": "Nicholas Pooran",
    "Washington Freedom": "Glenn Maxwell",
    "San Francisco Unicorns": "Matt Short",
    "Texas Super Kings": "Faf du Plessis",
    "Seattle Orcas": "Sikandar Raza",
    "LA Knight Riders": "Jason Holder",
    "Birmingham Phoenix": "Jacob Bethell",
    "MI London": "Sam Curran",
    "Manchester Super Giants": "Aiden Markram",
    "Trent Rockets": "Sam Billings",
    "Welsh Fire": "Phil Salt",
    "Adelaide Strikers Women": "Tahlia McGrath",
    "Brisbane Heat Women": "Georgia Redmayne",
    "Hobart Hurricanes Women": "Nicola Carey",
    "Melbourne Renegades Women": "Sophie Molineux",
    "Melbourne Stars Women": "Meg Lanning",
    "Perth Scorchers Women": "Beth Mooney",
    "Sydney Sixers Women": "Ashleigh Gardner",
    "Sydney Thunder Women": "Phoebe Litchfield"
};

// International men's teams: format-wise captains.
// If a format has no separately confirmed captain in the latest available
// captain listing, the most recently documented captain is used as fallback.
const internationalCaptains = {
    "Afghanistan": { "Test": "Rahmat Shah", "ODI": "Rahmat Shah", "T20": "Ibrahim Zadran" },
    "Australia": { "Test": "Pat Cummins", "ODI": "Mitchell Marsh", "T20": "Mitchell Marsh" },
    "Bangladesh": { "Test": "Najmul Hossain Shanto", "ODI": "Litton Das", "T20": "Litton Das" },
    "England": { "Test": "Joe Root", "ODI": "Harry Brook", "T20": "Jacob Bethell" },
    "India": { "Test": "Shubman Gill", "ODI": "Shubman Gill", "T20": "Shreyas Iyer" },
    "Ireland": { "Test": "Andrew Balbirnie", "ODI": "Paul Stirling", "T20": "Lorcan Tucker" },
    "New Zealand": { "Test": "Tom Latham", "ODI": "Mitchell Santner", "T20": "Mitchell Santner" },
    "Pakistan": { "Test": "Babar Azam", "ODI": "Shaheen Afridi", "T20": "Sahibzada Farhan" },
    "South Africa": { "Test": "Temba Bavuma", "ODI": "Temba Bavuma", "T20": "Aiden Markram" },
    "Sri Lanka": { "Test": "Kusal Mendis", "ODI": "Dasun Shanaka", "T20": "Dasun Shanaka" },
    "West Indies": { "Test": "Roston Chase", "ODI": "Shai Hope", "T20": "Shai Hope" },
    "Zimbabwe": { "Test": "Richard Ngarava", "ODI": "Sikandar Raza", "T20": "Sikandar Raza" },
    "United Arab Emirates": { "ODI": "Harpreet Singh", "T20": "Muhammad Waseem" },
    "UAE": { "ODI": "Harpreet Singh", "T20": "Muhammad Waseem" },
    "Oman": { "ODI": "Vinayak Shukla", "T20": "Vinayak Shukla" },
    // Women's national captaincies confirmed by 2026 board/tournament announcements
    "India Women": { "ODI": "Smriti Mandhana", "T20": "Smriti Mandhana" },
    "Pakistan Women": { "ODI": "Fatima Sana", "T20": "Fatima Sana" },
    "UAE Women": { "ODI": "Esha Oza", "T20": "Esha Oza" }
};

// Strict Ilmi eligibility: international fixtures + franchise leagues present in the Cricsheet training export.
const ilmiInternationalTeams = new Set(["Afghanistan","Africa XI","Argentina","Asia XI","Australia","Austria","Bahamas","Bahrain","Bangladesh","Barbados","Belgium","Belize","Bermuda","Bhutan","Botswana","Brazil","Bulgaria","Cambodia","Cameroon","Canada","Cayman Islands","Chile","China","Cook Islands","Costa Rica","Croatia","Cyprus","Czech Republic","Denmark","England","Estonia","Eswatini","Fiji","Finland","France","Gambia","Germany","Ghana","Gibraltar","Greece","Guernsey","Hong Kong","Hungary","ICC World XI","India","Indonesia","Iran","Ireland","Isle of Man","Israel","Italy","Ivory Coast","Japan","Jersey","Kenya","Kuwait","Lesotho","Luxembourg","Malawi","Malaysia","Maldives","Mali","Malta","Mexico","Mongolia","Mozambique","Myanmar","Namibia","Nepal","Netherlands","New Zealand","Nigeria","Norway","Oman","Pakistan","Panama","Papua New Guinea","Peru","Philippines","Portugal","Qatar","Romania","Rwanda","Samoa","Saudi Arabia","Scotland","Serbia","Seychelles","Sierra Leone","Singapore","Slovenia","South Africa","South Korea","Spain","Sri Lanka","St Helena","Suriname","Swaziland","Sweden","Switzerland","Tanzania","Thailand","Timor-Leste","Turkey","Turks and Caicos Island","Uganda","United Arab Emirates","United States of America","Uzbekistan","Vanuatu","West Indies","Zambia","Zimbabwe"].map(normalizeIlmiName));
const ilmiMajorCompetitions = new Set(["Indian Premier League","Pakistan Super League","Big Bash League","Women's Big Bash League","Bangladesh Premier League","Caribbean Premier League","Women's Caribbean Premier League","The Hundred Men's Competition","The Hundred Women's Competition","Lanka Premier League","International League T20","Major League Cricket","SA20","Nepal Premier League","Mzansi Super League","FairBreak Invitational Tournament","Women's Premier League","Women's Cricket Super League","Women's T20 Challenge","European T20 Premier League","Abu Dhabi T10","Abu Dhabi T10 League","IPL","PSL","BBL","WBBL","BPL","CPL","WCPL","The Hundred","LPL","ILT20","MLC","WPL","T10"].map(normalizeIlmiName));
function isIlmiInternationalTeam(name) {
    const raw = String(name || "").trim();
    const base = raw.replace(/\s+women$/i, "");
    const key = normalizeIlmiName(base);
    const aliases = { "usa":"unitedstatesofamerica", "unitedstates":"unitedstatesofamerica", "uae":"unitedarabemirates" };
    return ilmiInternationalTeams.has(aliases[key] || key);
}
function ilmiCaptainForEligibility(name, format) {
    const canonical = canonicalCricketTeamName(name) || String(name || "").trim();
    const normalized = normalizeIlmiName(canonical);
    const internationalKey = Object.keys(internationalCaptains)
        .find(key => normalizeIlmiName(key) === normalized);
    if (internationalKey) return internationalCaptains[internationalKey][format === "T10" ? "T20" : format] || "";
    const franchiseKey = Object.keys(teamCaptains)
        .find(key => normalizeIlmiName(key) === normalized);
    return franchiseKey ? teamCaptains[franchiseKey] : "";
}
function isIlmiEligibleFixture(team1, team2, competitionTitle, format = "T20") {
    const isInternational = isIlmiInternationalTeam(team1) && isIlmiInternationalTeam(team2);
    const competitionKey = normalizeIlmiName(competitionTitle);
    const isMajorLeague = ilmiMajorCompetitions.has(competitionKey) ||
        Array.from(ilmiMajorCompetitions).some(name => competitionKey.startsWith(name));
    if (!isInternational && !isMajorLeague) return false;
    // Fail closed until both teams have a current captain and Urdu mappings.
    return [team1, team2].every(name => {
        const captain = ilmiCaptainForEligibility(name, format);
        return Boolean(captain && urduCaptains[captain] && getUrduTeamName(name));
    });
}

const friendshipMatrix = {
    1: { friends: [1, 2, 3, 9], enemies: [6, 8] }, 2: { friends: [1, 2, 5], enemies: [4, 8, 9] },
    3: { friends: [1, 2, 3, 9], enemies: [5, 6] }, 4: { friends: [1, 5, 6, 7], enemies: [2, 8, 9] },
    5: { friends: [1, 4, 5, 6], enemies: [] }, 6: { friends: [4, 5, 6, 7], enemies: [1, 2, 3, 9] },
    7: { friends: [4, 6, 7], enemies: [1, 2, 9] }, 8: { friends: [4, 5, 6], enemies: [1, 2, 9] },
    9: { friends: [1, 2, 3, 9], enemies: [4, 6, 8] }
};

// --- ILMI FUNCTIONS ---
function calculateAbjad(word) {
    let total = 0;
    for (let char of word) { if (abjadValues[char]) total += abjadValues[char]; }
    return total;
}

function reduceToSingle(num) {
    while (num > 9) { num = num.toString().split('').reduce((sum, digit) => sum + parseInt(digit), 0); }
    return num;
}

function getMultiplier(teamNum, contextNum) {
    let team = reduceToSingle(teamNum);
    let context = reduceToSingle(contextNum);
    let contextRules = friendshipMatrix[context] || { friends: [], enemies: [] };
    if (contextRules.friends.includes(team)) return 1.15; 
    if (contextRules.enemies.includes(team)) return 0.85; 
    return 1.0;
}

// Toss Time is a separate Ilmi factor; it does not replace the existing match-time factor.
function getIlmiTossTimeNumber(timeValue) {
    const match = String(timeValue || "").match(/^([01]\d|2[0-3]):([0-5]\d)$/);
    if (!match) return null;
    const digitSum = String(timeValue).replace(":", "").split("")
        .reduce((sum, digit) => sum + Number(digit), 0);
    const reduced = reduceToSingle(digitSum);
    return reduced || 9;
}

function getIlmiTossTimeCompatibility(teamBaseNumber, tossTimeNumber) {
    const teamNumber = reduceToSingle(teamBaseNumber);
    const rules = friendshipMatrix[tossTimeNumber] || { friends: [], enemies: [] };
    if (rules.friends.includes(teamNumber)) return { status: "Friendly", multiplier: 1.03 };
    if (rules.enemies.includes(teamNumber)) return { status: "Hostile", multiplier: 0.97 };
    return { status: "Neutral", multiplier: 1.00 };
}

const ilmiChaldeanPlanets = ["Saturn", "Jupiter", "Mars", "Sun", "Venus", "Mercury", "Moon"];
const ilmiPlanetNumbers = { Sun: 1, Moon: 2, Jupiter: 3, Mars: 9, Venus: 6, Mercury: 5, Saturn: 8 };
const ilmiWeekdayRulers = ["Sun", "Moon", "Mars", "Mercury", "Jupiter", "Venus", "Saturn"];
function ilmiMinutes(value) {
    const m = String(value || "").match(/^([01]\d|2[0-3]):([0-5]\d)$/);
    return m ? Number(m[1]) * 60 + Number(m[2]) : null;
}
function getIlmiPlanetaryHour(timeValue, sunriseValue, sunsetValue, nextSunriseValue, weekdayIndex) {
    const now = ilmiMinutes(timeValue), sunrise = ilmiMinutes(sunriseValue);
    const sunset = ilmiMinutes(sunsetValue), nextSunrise = ilmiMinutes(nextSunriseValue);
    if ([now, sunrise, sunset, nextSunrise].some(v => v === null) || sunrise >= sunset) return null;
    const rulerIndex = ilmiChaldeanPlanets.indexOf(ilmiWeekdayRulers[weekdayIndex]);
    if (rulerIndex < 0) return null;
    let hourIndex, segment, start;
    if (now >= sunrise && now < sunset) {
        segment = (sunset - sunrise) / 12;
        hourIndex = Math.min(11, Math.floor((now - sunrise) / segment));
        start = sunrise + hourIndex * segment;
    } else if (now >= sunset) {
        segment = (1440 - sunset + nextSunrise) / 12;
        hourIndex = 12 + Math.min(11, Math.floor((now - sunset) / segment));
        start = sunset + (hourIndex - 12) * segment;
    } else {
        return { error: "Toss sunrise se pehle hai; previous sunset timing bhi verify karni hogi." };
    }
    const planet = ilmiChaldeanPlanets[(rulerIndex + hourIndex) % 7];
    return { planet, number: ilmiPlanetNumbers[planet], hour: hourIndex + 1,
        startsAt: String(Math.floor(start / 60) % 24).padStart(2,"0") + ":" + String(Math.floor(start % 60)).padStart(2,"0") };
}
function getIlmiMatrixRelation(number, contextNumber) {
    const n = reduceToSingle(number), rules = friendshipMatrix[reduceToSingle(contextNumber)] || { friends: [], enemies: [] };
    if (rules.friends.includes(n)) return { status: "Friendly", multiplier: 1.03 };
    if (rules.enemies.includes(n)) return { status: "Hostile", multiplier: 0.97 };
    return { status: "Neutral", multiplier: 1.00 };
}

function applyIlmiTossTimeFactor() {
    const state = window.ilmiTossBaseState;
    const result = document.getElementById("ilmi-toss-result");
    const timeInput = document.getElementById("ilmi-toss-time");
    if (!state || !result || !timeInput) return;
    const tossTimeNumber = getIlmiTossTimeNumber(timeInput.value);
    if (tossTimeNumber === null) {
        result.textContent = "Exact toss time HH:MM enter karein.";
        return;
    }
    const tossWinner = document.getElementById("toss-winner")?.value || "";
    const tossDecision = document.getElementById("toss-decision")?.value || "";
    if (![state.team1, state.team2].includes(tossWinner) || !tossDecision) {
        result.textContent = "Toss winner aur Bat/Field decision select karein.";
        return;
    }
    if (state.matchStartTime && tossTimeNumber !== null && timeInput.value >= state.matchStartTime) {
        result.textContent = "Toss time scheduled match start se pehle hona chahiye (venue local time).";
        return;
    }
    if (!state.nextSunrise) {
        result.textContent = "Planetary hour ke liye next-day sunrise timing load nahi hui.";
        return;
    }
    const planetary = getIlmiPlanetaryHour(timeInput.value, state.sunrise, state.sunset, state.nextSunrise, state.weekdayIndex);
    if (!planetary || planetary.error) {
        result.textContent = planetary?.error || "Planetary hour calculate nahi ho saka.";
        return;
    }
    const winnerIsA = tossWinner === state.team1;
    const winnerBase = winnerIsA ? state.baseA : state.baseB;
    const teamAdad = winnerIsA ? state.teamAdadA : state.teamAdadB;
    const captainAdad = winnerIsA ? state.captainAdadA : state.captainAdadB;
    const teamRelation = getIlmiMatrixRelation(teamAdad, planetary.number);
    const captainRelation = getIlmiMatrixRelation(captainAdad, planetary.number);
    const planetMultiplier = teamRelation.multiplier === captainRelation.multiplier ? teamRelation.multiplier : 1.00;
    const decisionAdad = reduceToSingle(calculateAbjad(tossDecision === "bat" ? "ضرب" : "دفاع"));
    const decisionRelation = getIlmiMatrixRelation(winnerBase, decisionAdad);
    const digitRelationA = getIlmiTossTimeCompatibility(state.baseA, tossTimeNumber);
    const digitRelationB = getIlmiTossTimeCompatibility(state.baseB, tossTimeNumber);
    const winnerFactor = planetMultiplier * decisionRelation.multiplier;
    const finalA = state.baseA * state.contextMultA * state.matchTimeMultA * digitRelationA.multiplier * (winnerIsA ? winnerFactor : 1);
    const finalB = state.baseB * state.contextMultB * state.matchTimeMultB * digitRelationB.multiplier * (!winnerIsA ? winnerFactor : 1);
    const winner = finalA > finalB ? state.team1 : (finalB > finalA ? state.team2 : "Tie");
    result.innerHTML =
        '<div>Planetary Hour: <b>' + planetary.planet + '</b> (Hour ' + planetary.hour + ', ' + planetary.startsAt + ') — Number <b>' + planetary.number + '</b></div>' +
        '<div>Toss: <b>' + tossWinner + '</b> — <b>' + (tossDecision === "bat" ? "Bat First" : "Field First") + '</b></div>' +
        '<div>Winner team compatibility: ' + teamRelation.status + '; captain: ' + captainRelation.status + '; decision: ' + decisionRelation.status + '</div>' +
        '<div>Time-number compatibility: ' + state.team1 + ' ' + digitRelationA.status + ' / ' + state.team2 + ' ' + digitRelationB.status + '</div>' +
        '<div><b>Final Ilmi scores:</b> ' + state.team1 + ' ' + finalA.toFixed(2) + ' | ' + state.team2 + ' ' + finalB.toFixed(2) + '</div>' +
        '<div><b>Ilmi result: ' + winner + '</b></div>';
    const scoreCells = document.querySelectorAll("#ilmi-content table tr td:last-child");
    if (scoreCells.length >= 2) { scoreCells[0].textContent = finalA.toFixed(2); scoreCells[1].textContent = finalB.toFixed(2); }
    const winnerLabel = document.querySelector("#ilmi-content > div[style*='text-align: center']");
    if (winnerLabel) winnerLabel.textContent = "🌟 " + winner + " Ka Pala Bhari Hai!";
}
function numberToUrdu(num) {
    if (num <= 100) return urduNumbers[num] || num;
    if (num < 1000) {
        let h = Math.floor(num / 100), r = num % 100;
        return urduNumbers[h] + " سو" + (r > 0 ? " " + (urduNumbers[r] || r) : "");
    }
    let th = Math.floor(num / 1000), h = Math.floor((num % 1000) / 100), r = num % 100;
    return urduNumbers[th] + " ہزار" + (h > 0 ? " " + urduNumbers[h] + " سو" : "") + (r > 0 ? " " + (urduNumbers[r] || r) : "");
}

// Resolve every cricket venue globally from feed coordinates or Open-Meteo geocoding.
// Never depend on a country-specific hardcoded stadium/timezone list.
function validVenueCoordinates(latitude, longitude) {
    const lat = Number(latitude), lon = Number(longitude);
    return Number.isFinite(lat) && Number.isFinite(lon) &&
        lat >= -90 && lat <= 90 && lon >= -180 && lon <= 180 &&
        !(lat === 0 && lon === 0) ? { latitude: lat, longitude: lon } : null;
}

function extractVenueCoordinates(venueMeta = {}) {
    const candidates = [
        [venueMeta.latitude, venueMeta.longitude],
        [venueMeta.lat, venueMeta.lon],
        [venueMeta.lat, venueMeta.lng],
        [venueMeta.geo?.latitude, venueMeta.geo?.longitude],
        [venueMeta.coordinates?.latitude, venueMeta.coordinates?.longitude],
        [venueMeta.coordinates?.lat, venueMeta.coordinates?.lng]
    ];
    for (const pair of candidates) {
        const coords = validVenueCoordinates(pair[0], pair[1]);
        if (coords) return coords;
    }
    return null;
}

function isValidIanaTimezone(zone) {
    if (!zone || typeof zone !== 'string') return false;
    try {
        new Intl.DateTimeFormat('en-US', { timeZone: zone }).format(new Date());
        return true;
    } catch (_) { return false; }
}

// Global venue resolver: use feed coordinates first, then an exact named-ground POI.
// City-centre coordinates are deliberately rejected because they are not venue-accurate.
// Team names and competition are retained as context, never treated as proof of venue.
const VENUE_CACHE_KEY = "ilmi_verified_venue_locations_v3";
const VENUE_CACHE_TTL = 30 * 24 * 60 * 60 * 1000;

function normalizeVenueText(value) {
    return String(value || "").normalize("NFKD").toLowerCase()
        .replace(/&/g, "and").replace(/[^a-z0-9]+/g, " ").trim();
}
let globalGroundRegistryPromise = null;
async function loadGlobalGroundRegistry() {
    if (!globalGroundRegistryPromise) {
        globalGroundRegistryPromise = fetch("./data/grounds.json", { cache: "force-cache" })
            .then(response => response.ok ? response.json() : null)
            .then(data => Array.isArray(data?.grounds) ? data.grounds : [])
            .catch(() => []);
    }
    return globalGroundRegistryPromise;
}
async function findGlobalGround(venue) {
    const target = normalizeVenueText(venue);
    if (!target) return null;
    const grounds = await loadGlobalGroundRegistry();
    const matches = grounds.filter(ground => {
        const names = [ground.name, ...(ground.aliases || [])]
            .map(normalizeVenueText).filter(Boolean);
        // Match a canonical ground name when a provider appends its city,
        // region or country (for example, "Bay Oval, Mount Maunganui").
        return names.some(name => target === name || target.startsWith(name + " "));
    });
    if (matches.length !== 1) return null;
    const ground = matches[0];
    // A provider venue-name match is not proof that registry coordinates were verified.
    // Unverified entries must continue through the live POI resolution path below.
    if (ground.verification_status !== "verified") return null;
    const coords = validVenueCoordinates(ground.latitude, ground.longitude);
    if (!coords || !isValidIanaTimezone(ground.timezone)) return null;
    return {
        ...coords, timezone: ground.timezone, source: "global-ground-directory",
        confidence: ground.verification_status === "verified" ? 100 : 85,
        resolvedName: ground.name, resolvedCity: ground.city,
        resolvedCountry: ground.country,
        verificationStatus: ground.verification_status || "needs_user_verification"
    };
}
function readVenueCache(key) {
    try {
        const cache = JSON.parse(localStorage.getItem(VENUE_CACHE_KEY) || "{}");
        const item = cache[key];
        if (item && Date.now() - item.savedAt < VENUE_CACHE_TTL &&
            validVenueCoordinates(item.latitude, item.longitude) && isValidIanaTimezone(item.timezone)) return item;
    } catch (_) {}
    return null;
}
function writeVenueCache(key, location) {
    try {
        const cache = JSON.parse(localStorage.getItem(VENUE_CACHE_KEY) || "{}");
        cache[key] = { ...location, savedAt: Date.now() };
        const entries = Object.entries(cache).sort((a,b) => (b[1].savedAt || 0) - (a[1].savedAt || 0)).slice(0,250);
        localStorage.setItem(VENUE_CACHE_KEY, JSON.stringify(Object.fromEntries(entries)));
    } catch (_) {}
}
function collectVenueHints(meta = {}) {
    const values = [];
    const visit = (obj, depth = 0) => {
        if (!obj || typeof obj !== "object" || depth > 2) return;
        for (const [key,value] of Object.entries(obj)) {
            if (typeof value === "string" && /(city|town|district|country|venue|ground|stadium|location|address)/i.test(key)) values.push(value);
            else if (value && typeof value === "object") visit(value, depth + 1);
        }
    };
    visit(meta);
    return [...new Set(values.map(v => v.trim()).filter(Boolean))];
}
async function timezoneForCoordinates(coords) {
    try {
        const url = `https://api.open-meteo.com/v1/forecast?latitude=${coords.latitude}&longitude=${coords.longitude}&daily=sunrise&forecast_days=1&timezone=auto`;
        const response = await fetch(url);
        if (!response.ok) return "";
        const data = await response.json();
        return isValidIanaTimezone(data.timezone) ? data.timezone : "";
    } catch (_) { return ""; }
}
async function resolveVenueLocation(city, country, venue, venueMeta = {}, timezoneHint = '', matchContext = {}) {
    // Verified venue registry: exact aliases bypass unreliable/missing feed geodata.
    // TU International Cricket Ground is in Kirtipur, Nepal (IANA zone Asia/Kathmandu).
    const verifiedGrounds = {
        "zayed cricket stadium": { latitude: 24.3966, longitude: 54.5407, timezone: "Asia/Dubai", name: "Zayed Cricket Stadium", city: "Abu Dhabi", country: "United Arab Emirates" },
        "sheikh zayed stadium": { latitude: 24.3966, longitude: 54.5407, timezone: "Asia/Dubai", name: "Zayed Cricket Stadium", city: "Abu Dhabi", country: "United Arab Emirates" },
        "sheikh zayed cricket stadium": { latitude: 24.3966, longitude: 54.5407, timezone: "Asia/Dubai", name: "Zayed Cricket Stadium", city: "Abu Dhabi", country: "United Arab Emirates" },
        "zayed sports city cricket stadium": { latitude: 24.3966, longitude: 54.5407, timezone: "Asia/Dubai", name: "Zayed Cricket Stadium", city: "Abu Dhabi", country: "United Arab Emirates" },
        "abu dhabi cricket stadium": { latitude: 24.3966, longitude: 54.5407, timezone: "Asia/Dubai", name: "Zayed Cricket Stadium", city: "Abu Dhabi", country: "United Arab Emirates" },
        "tribhuvan university international cricket ground": { latitude: 27.67806, longitude: 85.29056, timezone: "Asia/Kathmandu", name: "Tribhuvan University International Cricket Ground", city: "Kirtipur", country: "Nepal" },
        "tu international cricket ground": { latitude: 27.67806, longitude: 85.29056, timezone: "Asia/Kathmandu", name: "Tribhuvan University International Cricket Ground", city: "Kirtipur", country: "Nepal" },
        "tu cricket ground": { latitude: 27.67806, longitude: 85.29056, timezone: "Asia/Kathmandu", name: "Tribhuvan University International Cricket Ground", city: "Kirtipur", country: "Nepal" },
        "kirtipur cricket ground": { latitude: 27.67806, longitude: 85.29056, timezone: "Asia/Kathmandu", name: "Tribhuvan University International Cricket Ground", city: "Kirtipur", country: "Nepal" },
        "rawalpindi cricket stadium": { latitude: 33.65139, longitude: 73.07611, timezone: "Asia/Karachi", name: "Rawalpindi Cricket Stadium", city: "Rawalpindi", country: "Pakistan" },
        "lc de villiers oval": { latitude: -25.750873, longitude: 28.247124, timezone: "Africa/Johannesburg", name: "LC de Villiers Oval", city: "Pretoria", country: "South Africa" },
        "tuks cricket oval": { latitude: -25.750873, longitude: 28.247124, timezone: "Africa/Johannesburg", name: "LC de Villiers Oval", city: "Pretoria", country: "South Africa" },
        "willowmoore park": { latitude: -26.19528, longitude: 28.31806, timezone: "Africa/Johannesburg", name: "Willowmoore Park", city: "Benoni", country: "South Africa" },
        "sahara willowmoore park": { latitude: -26.19528, longitude: 28.31806, timezone: "Africa/Johannesburg", name: "Willowmoore Park", city: "Benoni", country: "South Africa" },
        "north sydney oval": { latitude: -33.83194, longitude: 151.20944, timezone: "Australia/Sydney", name: "North Sydney Oval", city: "North Sydney", country: "Australia" },
        "entebbe cricket oval": { latitude: 0.0525425, longitude: 32.4675322, timezone: "Africa/Kampala", name: "Entebbe Cricket Oval", city: "Entebbe", country: "Uganda" }
    };
    const globalGround = await findGlobalGround(venue);
    if (globalGround) return globalGround;
    const venueKey = normalizeVenueText(venue);
    const verifiedGround = verifiedGrounds[venueKey] || Object.entries(verifiedGrounds)
        .find(([knownName]) => venueKey.startsWith(knownName + " "))?.[1];
    if (verifiedGround && isValidIanaTimezone(verifiedGround.timezone)) {
        const { name, city, country, ...coordinates } = verifiedGround;
        return { ...coordinates, source: "verified-venue-registry", confidence: 100,
            resolvedName: name, resolvedCity: city, resolvedCountry: country };
    }

    const directCoords = extractVenueCoordinates(venueMeta);
    if (directCoords) {
        const timezone = await timezoneForCoordinates(directCoords);
        if (timezone) return { ...directCoords, timezone, source: 'match-feed-coordinates', confidence: 100 };
    }

    const clean = value => {
        const v = String(value || '').trim();
        return !v || /^(unknown|null|n\/a|none)$/i.test(v) ? '' : v;
    };
    city = clean(city); country = clean(country); venue = clean(venue);
    const cacheKey = [venue, city, country].map(normalizeVenueText).join('|');
    const cached = readVenueCache(cacheKey);
    if (cached) return { ...cached, source: 'verified-cache' };

    // Capture every useful feed field for diagnostics and future disambiguation.
    const context = {
        teams: [matchContext.team1, matchContext.team2].filter(Boolean),
        competition: matchContext.competition || '',
        format: matchContext.format || '',
        startTime: matchContext.startTime || '',
        hints: collectVenueHints(venueMeta)
    };
    const venueNorm = normalizeVenueText(venue);
    const cityNorm = normalizeVenueText(city);
    const countryNorm = normalizeVenueText(country);
    const candidates = [];

    // Photon indexes OpenStreetMap POIs, including many named cricket grounds.
    // Exact POI-name matches are preferred over fuzzy city matches.
    if (venue) {
        const photonQueries = [];
        if (city || country) photonQueries.push([venue, city, country].filter(Boolean).join(', '));
        photonQueries.push(venue);
        for (const query of [...new Set(photonQueries)]) {
            try {
                const response = await fetch(`https://photon.komoot.io/api/?q=${encodeURIComponent(query)}&limit=15&lang=en`);
                if (!response.ok) continue;
                const data = await response.json();
                for (const feature of (data.features || [])) {
                    const p = feature.properties || {};
                    const coords = validVenueCoordinates(feature.geometry?.coordinates?.[1], feature.geometry?.coordinates?.[0]);
                    if (!coords) continue;
                    const nameNorm = normalizeVenueText(p.name || p.street || '');
                    const resultCountry = normalizeVenueText(p.country || '');
                    const resultCity = normalizeVenueText(p.city || p.locality || p.county || '');
                    let score = 0;
                    if (venueNorm && nameNorm === venueNorm) score += 70;
                    else if (venueNorm && (nameNorm.includes(venueNorm) || venueNorm.includes(nameNorm))) score += 38;
                    if (countryNorm && resultCountry === countryNorm) score += 22;
                    else if (countryNorm && resultCountry && (resultCountry.includes(countryNorm) || countryNorm.includes(resultCountry))) score += 14;
                    if (cityNorm && resultCity === cityNorm) score += 18;
                    else if (cityNorm && resultCity && (resultCity.includes(cityNorm) || cityNorm.includes(resultCity))) score += 10;
                    const category = normalizeVenueText([p.osm_key,p.osm_value,p.type].join(' '));
                    if (/stadium|sports|pitch|track|leisure|ground/.test(category)) score += 12;
                    if (venueNorm && nameNorm && score >= 35) candidates.push({
                        ...coords, name: p.name || '', country: p.country || '', city: p.city || p.locality || '',
                        score, source: 'openstreetmap-photon'
                    });
                }
            } catch (error) { console.warn('Venue POI search failed:', query, error); }
        }
    }

    // Photon can return the same named ground from multiple query variants.
    // Treat nearby identical-name hits as one POI before comparing confidence;
    // otherwise duplicate copies make the best-vs-second score gap zero and
    // incorrectly reject a valid venue (for example, North Sydney Oval).
    const uniqueCandidates = [];
    for (const candidate of candidates) {
        const candidateName = normalizeVenueText(candidate.name);
        const duplicate = uniqueCandidates.find(existing => {
            if (!candidateName || normalizeVenueText(existing.name) !== candidateName) return false;
            const toRad = value => value * Math.PI / 180;
            const dLat = toRad(candidate.latitude - existing.latitude);
            const dLon = toRad(candidate.longitude - existing.longitude);
            const lat1 = toRad(existing.latitude), lat2 = toRad(candidate.latitude);
            const haversine = Math.sin(dLat / 2) ** 2 +
                Math.cos(lat1) * Math.cos(lat2) * Math.sin(dLon / 2) ** 2;
            const distanceKm = 6371 * 2 * Math.atan2(Math.sqrt(haversine), Math.sqrt(1 - haversine));
            return distanceKm <= 0.5;
        });
        if (!duplicate) uniqueCandidates.push(candidate);
        else if (candidate.score > duplicate.score) Object.assign(duplicate, candidate);
    }
    candidates.length = 0;
    candidates.push(...uniqueCandidates);
    candidates.sort((a,b) => b.score - a.score);
    if (candidates.length) {
        const best = candidates[0], second = candidates[1];
        // Require a strong venue-name match and separation from competing candidates.
        if (best.score >= 65 && (!second || best.score - second.score >= 12)) {
            const timezone = await timezoneForCoordinates(best);
            if (timezone) {
                const resolved = { latitude: best.latitude, longitude: best.longitude, timezone,
                    source: best.source, resolvedName: best.name, resolvedCountry: best.country,
                    confidence: best.score };
                writeVenueCache(cacheKey, resolved);
                return resolved;
            }
        }
    }

    // Never substitute city-centre coordinates for a cricket venue. That can
    // shift Maghrib and planetary-hour calculations by a material amount.
    console.warn('Venue unresolved; match context retained but not used as geographic proof', context);
    return null;
}
async function fetchMaghribTime(location, dateStr) {
    const empty = { maghrib: null, sunrise: null, sunset: null, timezone: location?.timezone || null, ok: false, error: 'not-requested' };
    const coords = location && validVenueCoordinates(location.latitude, location.longitude);
    if (!coords || !isValidIanaTimezone(location.timezone)) {
        return { ...empty, error: 'invalid-location-or-timezone' };
    }

    const parseTime = value => {
        if (value == null) return null;
        const match = String(value).trim().match(/(\d{1,2}:\d{2})(?::\d{2})?/);
        if (!match) return null;
        const [hour, minute] = match[1].split(':').map(Number);
        return hour >= 0 && hour <= 23 && minute >= 0 && minute <= 59
            ? `${String(hour).padStart(2, '0')}:${String(minute).padStart(2, '0')}` : null;
    };

    // First ask AlAdhan to calculate timezone from coordinates itself. This avoids
    // a valid IANA zone string being rejected/misinterpreted by an upstream proxy.
    const attempts = [
        { label: 'coordinates-auto-timezone', params: `latitude=${coords.latitude}&longitude=${coords.longitude}&method=4` },
        { label: 'coordinates-explicit-timezone', params: `latitude=${coords.latitude}&longitude=${coords.longitude}&method=4&timezonestring=${encodeURIComponent(location.timezone)}` }
    ];
    let lastError = 'no-response';
    for (const attempt of attempts) {
        try {
            const url = `https://api.aladhan.com/v1/timings/${encodeURIComponent(dateStr)}?${attempt.params}`;
            const response = await fetch(url, { method: 'GET', headers: { 'Accept': 'application/json' } });
            const raw = await response.text();
            let data;
            try { data = JSON.parse(raw); } catch (_) {
                lastError = `non-json-response-${response.status}`;
                console.warn('AlAdhan returned non-JSON response', { attempt: attempt.label, status: response.status, body: raw.slice(0, 300) });
                continue;
            }
            if (!response.ok || Number(data.code) !== 200) {
                lastError = `http-${response.status}-api-${data.code || 'unknown'}`;
                console.warn('AlAdhan prayer request failed', { attempt: attempt.label, status: response.status, code: data.code, statusText: data.status, body: data.data || data.message });
                continue;
            }
            const timings = data.data?.timings || {};
            const maghrib = parseTime(timings.Maghrib || timings.maghrib) || parseTime(timings.Sunset || timings.sunset);
            const sunrise = parseTime(timings.Sunrise || timings.sunrise);
            const sunset = parseTime(timings.Sunset || timings.sunset);
            if (maghrib && sunrise && sunset) {
                return { maghrib, sunrise, sunset, timezone: location.timezone, ok: true,
                    source: attempt.label, date: dateStr };
            }
            lastError = `missing-times-${Object.keys(timings).join(',') || 'empty-timings'}`;
            console.warn('AlAdhan response missing required prayer times', { attempt: attempt.label, date: dateStr, keys: Object.keys(timings), data });
        } catch (error) {
            lastError = error?.message || 'network-or-cors-error';
            console.warn('AlAdhan fetch threw an error', { attempt: attempt.label, error });
        }
    }
    return { ...empty, error: lastError, date: dateStr };
}
// Validate a timezone supplied by the match feed without relying on a country list.
function resolveGroundTimezone(location, hint = '') {
    if (isValidIanaTimezone(location?.timezone)) return location.timezone;
    return isValidIanaTimezone(hint) ? hint : '';
}

function getDatePartsInTimezone(date, timeZone) {
    const parts = new Intl.DateTimeFormat("en-CA", {
        timeZone, year: "numeric", month: "2-digit", day: "2-digit"
    }).formatToParts(date);
    const values = Object.fromEntries(parts.filter(p => p.type !== "literal").map(p => [p.type, p.value]));
    return { year: values.year, month: values.month, day: values.day,
        iso: `${values.year}-${values.month}-${values.day}` };
}

function addOneIsoDay(isoDate) {
    const date = new Date(`${isoDate}T12:00:00Z`);
    date.setUTCDate(date.getUTCDate() + 1);
    return date.toISOString().slice(0, 10);
}

// ==========================================
// POPUP HTML
// ==========================================
const popupHTML = `
<div id="prediction-modal" style="display:none; position:fixed; top:0; left:0; width:100%; height:100%; background:rgba(0,0,0,0.8); z-index:1000; align-items:center; justify-content:center;">
    <div style="background:#131b2e; padding:20px; border-radius:12px; width:90%; max-width:400px; border:1px solid #00ffcc; max-height: 90vh; overflow-y: auto;">
        <h3 style="color:#00ffcc; margin-top:0;">Match Prediction</h3>
        <p id="modal-match-name" style="color:white; font-weight:bold; font-size: 16px;"></p>
        <p id="modal-venue" style="color:#94a3b8; font-size:12px; margin-top:-10px; margin-bottom:15px;"></p>
        
        <div style="background: #0f172a; padding: 10px; border-radius: 8px; margin-bottom: 15px; border: 1px solid #334155;">
            <p style="color: #fbbf24; margin: 0 0 5px 0; font-size: 12px; font-weight: bold;">📊 Pre-Toss Neutral Prediction</p>
            <div id="pre-toss-result" style="color: white; font-size: 14px;">Calculating...</div>
        </div>
        <div id="prediction-model-note" style="font-size:11px; line-height:1.45; color:#94a3b8; margin:0 0 14px 0;">
            Model estimate uses team identity, format, venue, Elo ratings, recent team form, head-to-head and toss inputs. It does not use confirmed playing XI, player availability, pitch or weather. Probabilities are estimates and are not calibrated guarantees.
        </div>
        <div id="checkpoint-scenario-area" style="display:block; margin:0 0 15px 0; padding:11px; border-radius:8px; border:1px solid #7c3aed; background:#171329; color:#e2e8f0; font-size:12px;">
            <b style="color:#c4b5fd;">🧠 New AI Scenario Model</b>
            <p style="margin:6px 0 0;color:#94a3b8;">Separate model — waiting for match context.</p>
        </div>
        
        <label style="color:#94a3b8; font-size:14px;">Toss Winner:</label>
        <select id="toss-winner" style="width:100%; padding:8px; margin-bottom:10px; background:#0f172a; color:white; border:1px solid #334155; border-radius:6px;"><option value="">Select actual toss winner</option></select>
        <label style="color:#94a3b8; font-size:14px;">Toss Decision:</label>
        <select id="toss-decision" style="width:100%; padding:8px; margin-bottom:15px; background:#0f172a; color:white; border:1px solid #334155; border-radius:6px;">
            <option value="">Select actual toss decision</option><option value="bat">Bat First</option><option value="field">Field First</option>
        </select>
        
        <button id="get-prediction-btn" disabled style="width:100%; padding:10px; background:#475569; color:#cbd5e1; font-weight:bold; border:none; border-radius:6px; cursor:not-allowed;">Select actual toss details first</button>
        
        <div id="post-toss-area" style="display:none; margin-top:15px; padding: 10px; border-radius: 8px; border: 1px solid #00ffcc; background: #0b1120;">
            <p style="color: #00ffcc; margin: 0 0 5px 0; font-size: 12px; font-weight: bold;">🎯 Post-Toss Prediction & Impact</p>
            <div id="prediction-result" style="color:white; text-align:center; font-weight:bold;"></div>
        </div>
        
        <div id="ilmi-area" style="display:none; margin-top:15px; padding: 15px; border-radius: 8px; border: 1px solid #d946ef; background: #1a1525;">
            <h4 style="color:#d946ef; margin: 0 0 5px 0; font-size: 16px;">🔮 Ilmi Insight</h4>
            <span style="font-size: 11px; color: #94a3b8; display: block; margin-bottom: 10px;">Based on Abjad + Compatibility</span>
            <div id="ilmi-content" style="font-size: 13px;"></div>
        </div>
        
        <button onclick="document.getElementById('prediction-modal').style.display='none'" style="width:100%; padding:10px; background:transparent; color:#ff4d4d; border:none; margin-top:15px; cursor:pointer;">Close</button>
    </div>
</div>`;
document.body.insertAdjacentHTML('beforeend', popupHTML);

function wakeUpBackend() {}
function getFormattedDate(offset) { let d = new Date(); d.setDate(d.getDate() + offset); return d.toISOString().split('T')[0]; }

function savePrediction(matchId, team1, team2, predictedTeam, prob, fixture) {
    let history = JSON.parse(localStorage.getItem('ai_prediction_history_v3') || '[]');
    const previous = history.find(h => String(h.matchId) === String(matchId)) || {};
    history = history.filter(h => String(h.matchId) !== String(matchId));
    history.push({ ...previous, matchId: String(matchId), team1, team2, predictedTeam,
        probability: prob, date: previous.date || new Date().toISOString(),
        fixture: fixture ? { ...fixture } : previous.fixture });
    localStorage.setItem('ai_prediction_history_v3', JSON.stringify(history));
}

function getAccuracyStats() {
    let history = JSON.parse(localStorage.getItem('ai_prediction_history_v3') || '[]');
    let evaluated = history.filter(h => typeof h.isCorrect === 'boolean');
    let pending = history.filter(h => typeof h.isCorrect !== 'boolean');
    let correct = evaluated.filter(h => h.isCorrect === true).length;
    return { total: evaluated.length, correct: correct, pending: pending.length };
}

async function fetchMatches() {
    await ensureCricketTeamAliases();
    let container = document.getElementById("dynamic-prediction-area");
    let stats = getAccuracyStats();
    let accPercent = stats.total > 0 ? Math.round((stats.correct / stats.total) * 100) : 0;
    
    let dashboardHTML = `
        <div style="background: #0f172a; border: 1px solid #334155; border-radius: 8px; padding: 10px; margin-bottom: 15px; display: flex; justify-content: space-between; align-items: center;">
            <div style="color: #94a3b8; font-size: 13px;">🤖 <b>AI Accuracy:</b></div>
            <div style="color: #00ffcc; font-weight: bold; font-size: 14px;">
                ${stats.correct} / ${stats.total} Correct (${accPercent}%) 
                <span style="color: #fbbf24; font-size: 11px;">| ${stats.pending} Pending</span>
            </div>
        </div>
    `;

    let tabsHTML = `
        ${dashboardHTML}
        <div style="display: flex; justify-content: space-between; align-items: center; margin-bottom: 15px; flex-wrap: wrap; gap: 10px;">
            <div style="display: flex; gap: 5px;">
                <button id="tab-live" onclick="switchTab('live')" style="padding: 8px 12px; border-radius: 6px; border: none; font-weight: bold; cursor: pointer; background: #00ffcc; color: #000;">🔴 Live</button>
                <button id="tab-upcoming" onclick="switchTab('upcoming')" style="padding: 8px 12px; border-radius: 6px; border: 1px solid #334155; font-weight: bold; cursor: pointer; background: #131b2e; color: white;">⏳ Upcoming</button>
                <button id="tab-finished" onclick="switchTab('finished')" style="padding: 8px 12px; border-radius: 6px; border: 1px solid #334155; font-weight: bold; cursor: pointer; background: #131b2e; color: white;">✅ Finished</button>
            </div>
            <button id="refresh-matches" onclick="refreshCricketMatches(true)" style="padding: 8px 12px; border-radius: 6px; border: 1px solid #0ea5e9; font-weight: bold; cursor: pointer; background: #0b1423; color: #7dd3fc;">↻ Refresh</button>

        </div>
        <div id="matches-container"></div>`;
    
    if (!document.getElementById('tab-live')) { container.innerHTML = tabsHTML; } 
    else {
        let dash = container.querySelector('div[style*="border: 1px solid #334155"]');
        if(dash) dash.outerHTML = dashboardHTML;
    }

    let matchesContainer = document.getElementById("matches-container");
    matchesContainer.innerHTML = `<h3 style="color: #00ffcc; text-align: center;">🔄 Fetching Latest Data...</h3>`;

    let allMatches = [];

    try {
        const dataResponse = await fetch(`data/matches.json?ts=${Date.now()}`, { cache: "no-store" });
        if (!dataResponse.ok) throw new Error(`GitHub match snapshot unavailable: HTTP ${dataResponse.status}`);
        const snapshot = await dataResponse.json();
        allMatches = Array.isArray(snapshot.response?.items) ? snapshot.response.items : [];

        // Merge the persistent recent-results archive so completed fixtures do not
        // disappear when the current-day provider feed drops them.
        try {
            const archiveResponse = await fetch(`data/recent_results.json?ts=${Date.now()}`, { cache: "no-store" });
            if (archiveResponse.ok) {
                const archive = await archiveResponse.json();
                const byId = new Map(allMatches.map((m, i) => [String(m.match_id || ""), i]));
                (Array.isArray(archive.matches) ? archive.matches : []).forEach(archived => {
                    const id = String(archived?.match_id || "");
                    if (!id) return;
                    if (byId.has(id)) {
                        const index = byId.get(id);
                        const current = allMatches[index];
                        const currentResult = getMatchResultText(current);
                        const archivedResult = getMatchResultText(archived);
                        allMatches[index] = { ...archived, ...current,
                            status_note: currentResult ? current.status_note : (archived.status_note || archivedResult),
                            status_str: currentResult ? current.status_str : (archived.status_str || archivedResult),
                            result_text: current.result_text || archived.result_text,
                            result: current.result || archived.result,
                            match_ended: current.match_ended ?? archived.match_ended,
                            provider_metadata: { ...(archived.provider_metadata || {}), ...(current.provider_metadata || {}) } };
                    } else {
                        allMatches.push({ ...archived, archived_result: true });
                        byId.set(id, allMatches.length - 1);
                    }
                });
            }
        } catch (archiveError) {
            console.warn("Recent result archive unavailable; continuing with live feed.", archiveError);
        }

        // Restore previously predicted fixtures if the provider removes them from its current feed.
        const predictionHistory = JSON.parse(localStorage.getItem('ai_prediction_history_v3') || '[]');
        const feedIds = new Set(allMatches.map(m => String(m.match_id || '')));
        predictionHistory.forEach(entry => {
            const cachedFixture = entry?.fixture;
            const cachedId = String(entry?.matchId || '');
            if (cachedFixture && cachedId && !feedIds.has(cachedId)) {
                allMatches.push({ ...cachedFixture, match_id: cachedId, archived_from_prediction_history: true });
                feedIds.add(cachedId);
            }
        });

        liveMatches = []; upcomingMatches = []; finishedMatches = [];
        const seen = new Set();
        const nowSeconds = Math.floor(Date.now() / 1000);

        allMatches.forEach(m => {
            if (!m?.teama?.name || !m?.teamb?.name) return;

            // Deduplicate before classification so a fixture can appear in one tab only.
            const fixtureKey = String(m.match_id || [m.timestamp_start, m.teama.name, m.teamb.name].join('|'));
            if (seen.has(fixtureKey)) return;
            seen.add(fixtureKey);

            const matchBucket = classifyMatchStatus(m, nowSeconds);
            if (matchBucket === 'finished') {
                // Finished tab is a one-calendar-day view in the viewer's local timezone.
                if (isSameLocalMatchDay(m.timestamp_start)) finishedMatches.push(m);
            } else if (matchBucket === 'live') {
                liveMatches.push(m);
            } else if (matchBucket === 'upcoming') {
                upcomingMatches.push(m);
            }
            // Past fixtures without reliable started/ended evidence remain hidden.
        });

        // Prediction eligibility follows the same visible, classified fixture set.
        const visibleMatches = [...liveMatches, ...upcomingMatches, ...finishedMatches];
        allowedPredictionMatchIds = new Set(visibleMatches.map(m => String(m.match_id || m.timestamp_start || '')));

        upcomingMatches.sort((a,b) => Number(a.timestamp_start) - Number(b.timestamp_start));
        finishedMatches.sort((a,b) => Number(b.timestamp_start) - Number(a.timestamp_start));
        switchTab(liveMatches.length ? 'live' : (upcomingMatches.length ? 'upcoming' : 'finished'));
        
    } catch (e) { matchesContainer.innerHTML = `<div style="color:red; text-align:center;">Error: ${e.message}</div>`; }
}

function switchTab(tab) {
    currentTab = tab;
    ['live','upcoming','finished'].forEach(t => {
        let el = document.getElementById('tab-'+t);
        if(!el) return;
        el.style.background = t === tab ? '#00ffcc' : '#131b2e';
        el.style.color = t === tab ? '#000' : 'white';
        el.style.border = t === tab ? 'none' : '1px solid #334155';
    });
    let matchesToRender = [];
    if (tab === 'live') matchesToRender = liveMatches;
    if (tab === 'upcoming') matchesToRender = upcomingMatches;
    if (tab === 'finished') matchesToRender = finishedMatches;
    renderMatches(matchesToRender);
}

function normalizeMatchFormat(value) {
    const raw = String(value || "").trim().toLowerCase();
    // Use real word boundaries: escaped "\\b" matched a literal backslash,
    // causing plain "T10" / "T20" labels to bypass their format routes.
    if (/the hundred|hundred[- ]ball|100[- ]ball/.test(raw)) return "The Hundred";
    if (/\bt10\b|10[- ]overs?|ten[- ]overs?/.test(raw)) return "T10";
    if (raw.includes("test") || raw.includes("first class") || raw.includes("first-class") || raw.includes("multi-day") || raw.includes("multi day")) return "Test";
    if (raw.includes("odi") || raw.includes("list a") || raw.includes("one day") || raw.includes("50 over")) return "ODI";
    if (/\bt20\b|20[- ]overs?|twenty[- ]overs?|it20/.test(raw)) return "T20";
    return raw ? String(value).trim() : "Unknown";
}

function renderMatches(matches) {
    let container = document.getElementById("matches-container");
    if (!matches.length) {
        container.innerHTML = `<div style="text-align:center; color:#94a3b8; padding: 20px;">Is category mein filhal koi match nahi hai. Matches automatic update honge.</div>`;
        return;
    }
    let html = "";
    let history = JSON.parse(localStorage.getItem('ai_prediction_history_v3') || '[]');
    
    matches.forEach((m, index) => {
        let fmt = m.format_str || "Unknown";
        let matchType = normalizeMatchFormat(fmt);

        let time = new Date(m.timestamp_start * 1000).toLocaleString(undefined, { weekday: 'short', month: 'short', day: 'numeric', hour: '2-digit', minute: '2-digit' });
        let permissionMatchId = String(m.match_id || m.timestamp_start || '');
        let competitionTitle = m.competition?.title || m.competition?.name || m.competition_name || m.league?.name || m.tournament?.name || '';
        let predictionAllowed = allowedPredictionMatchIds.has(permissionMatchId);
        
        let statusText = currentTab === 'live' ? `<p style="color: #ff4d4d; margin: 0 0 5px 0; font-size: 0.85rem; font-weight: bold;">🔴 LIVE</p>` : '';
        
        const resultText = getMatchResultText(m);
        if (currentTab === 'finished' && resultText) {
            let note = resultText;
            statusText = `<p style="color: #00ffcc; margin: 0 0 5px 0; font-size: 0.85rem; font-weight: bold;">${note}</p>`;
            let savedPred = history.find(h => String(h.matchId) === String(m.match_id));
            if (savedPred) {
                let predictedTeam = savedPred.predictedTeam;
                let isDrawOrNoResult = /\b(draw|drawn|tie|tied|abandon|cancel|no result)\b/i.test(note);
                let actualWinner = isDrawOrNoResult ? "" : resolveResultWinnerTeam(note, m.teama?.name, m.teamb?.name);
                let isCorrect = actualWinner ? cricketTeamNamesEquivalent(predictedTeam, actualWinner) : null;
                let badgeColor = isCorrect === true ? '#22c55e' : (isCorrect === false ? '#ef4444' : '#fbbf24');
                let badgeText = isCorrect === true ? '✅ Prediction Correct'
                    : (isCorrect === false ? '❌ Prediction Wrong'
                    : (isDrawOrNoResult ? '➖ No winner — not evaluated' : '⚠️ Winner name not recognized — not evaluated'));
                statusText += `
                    <div style="margin-top: 8px; background: rgba(0,0,0,0.3); padding: 8px; border-radius: 6px; border: 1px dashed ${badgeColor};">
                        <p style="color: #cbd5e1; margin: 0 0 4px 0; font-size: 0.75rem;">AI predicted: <b>${predictedTeam}</b></p>
                        <p style="color: ${badgeColor}; margin: 0; font-size: 0.8rem; font-weight: bold;">${badgeText}</p>
                    </div>`;
                savedPred.fixture = { ...m };
                savedPred.isCorrect = isCorrect;
                localStorage.setItem('ai_prediction_history_v3', JSON.stringify(history));
            } else { statusText += `<p style="color: #94a3b8; margin: 5px 0 0 0; font-size: 0.75rem; font-style: italic;">AI prediction not recorded.</p>`; }
        }

        html += `
            <div style="background: #131b2e; padding: 15px; margin: 10px 0; border-radius: 12px; border: 1px solid rgba(0,255,204,0.2);">
                <p style="color: #00ffcc; font-size: 0.8rem; margin: 0 0 5px 0;">${(competitionTitle || 'MATCH').toUpperCase()} | ${m.format_str || matchType}</p>
                <h4 style="color: #fff; margin: 0 0 5px 0;">${m.teama.name} vs ${m.teamb.name}</h4>
                <p style="color: #cbd5e1; font-size: 0.85rem; margin: 0 0 5px 0;">🏟️ ${m.venue?.name || 'Unknown'}</p>
                ${statusText}
                <p style="color: #64748b; font-size: 0.7rem; margin: 0 0 4px 0;">Match ID: ${permissionMatchId} | Competition: ${competitionTitle || 'Unknown'}</p>
                <p style="color: #fbbf24; font-size: 0.85rem; margin: 0 0 10px 0;">📅 ${time}</p>
                ${currentTab !== 'finished' ? `<button class="predict-btn" data-index="${index}" style="width: 100%; padding: 8px; background: #00ffcc; border: none; border-radius: 6px; font-weight: bold; cursor: pointer;">🔮 Predict Winner</button>` : ''}
            </div>`;
    });
    container.innerHTML = html;

    let buttons = container.querySelectorAll('.predict-btn');
    buttons.forEach(btn => {
        btn.addEventListener('click', function() {
            let idx = parseInt(this.getAttribute('data-index'));
            let match = matches[idx];
            if (match) {
                let fmt = match.format_str || "Unknown";
                let matchType = normalizeMatchFormat(fmt);
                
                let t1 = match.teama ? match.teama.name : '';
                let t2 = match.teamb ? match.teamb.name : '';
                let v = match.venue && match.venue.name ? match.venue.name : '';
                let safeVenue = v.replace(/'/g, ""); 
                let matchId = match.match_id ? match.match_id : match.timestamp_start;
                let competitionTitle = match.competition?.title || match.competition?.name || match.competition_name || match.league?.name || match.tournament?.name || '';
                
                const venueMeta = match.venue || {};
                const city = venueMeta.location || venueMeta.city || venueMeta.town || venueMeta.locality || "";
                const country = venueMeta.country || venueMeta.country_name || "";
                const venueTimezoneHint = venueMeta.timezone || venueMeta.time_zone || venueMeta.tz || "";
                const matchContext = {
                    team1: t1, team2: t2,
                    competition: competitionTitle,
                    format: match.format_str || matchType,
                    startTime: match.timestamp_start || ""
                };

                openPredictModal(t1, t2, safeVenue, matchType, matchId, match.timestamp_start, currentTab === 'live', city, country, competitionTitle, venueTimezoneHint, venueMeta, matchContext, match.ai_prediction || {}, match);
            }
        });
    });
}

// ==========================================
// SEPARATE CHECKPOINT SCENARIO MODEL PANEL
// ==========================================
function escapeScenarioText(value) {
    return String(value ?? "").replace(/[&<>"']/g, char => ({
        "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    })[char]);
}

function renderCheckpointScenarioPanel(match, team1, team2) {
    const root = document.getElementById("checkpoint-scenario-area");
    if (!root) return;
    const payload = match?.checkpoint_ai_prediction;
    const title = '<b style="color:#c4b5fd;">🧠 New AI Scenario Model</b>';
    if (!payload) {
        root.innerHTML = title + '<p style="margin:6px 0 0;color:#94a3b8;">Naya model ka snapshot abhi available nahi.</p>';
        return;
    }
    if (payload.status === "unsupported_competition" || payload.status === "unsupported_match_conditions" || payload.status === "unavailable") {
        root.innerHTML = title + '<p style="margin:6px 0 0;color:#fbbf24;">' + escapeScenarioText(payload.message || "Is match ke liye verified scenario input available nahi.") + '</p>';
        return;
    }
    if (payload.status === "waiting_for_toss") {
        root.innerHTML = title + renderHistoricalRecords(payload.historical_records) + '<p style="margin:6px 0 0;color:#94a3b8;">' + escapeScenarioText(payload.message || "Toss confirm hone ka intezar hai.") + '</p>';
        return;
    }

    function renderHistoricalRecords(records) {
        if (!records || records.status !== "available") return "";
        const renderBands = (rows, heading) => {
            if (!Array.isArray(rows) || !rows.length) return "";
            return '<div style="margin-top:7px;"><b style="color:#fbbf24;">' + heading + '</b>' +
                rows.slice().sort((a, b) => Number(b.matches || 0) - Number(a.matches || 0)).slice(0, 12).map(row => '<div style="display:flex;justify-content:space-between;gap:7px;border-top:1px solid #334155;padding:5px 2px;font-size:10px;">' +
                '<span>' + escapeScenarioText(row.score_from) + '–' + escapeScenarioText(row.score_to) + ' (' + escapeScenarioText(row.matches) + ' matches)<br><small style="color:#94a3b8;">' + escapeScenarioText(row.first_date || "") + ' to ' + escapeScenarioText(row.last_date || "") + '</small></span>' +
                '<span>Defend ' + escapeScenarioText(row.defend_rate) + '% | Chase ' + escapeScenarioText(row.chase_rate) + '%</span></div>').join("") + '</div>';
        };
        const h2h = (records.head_to_head || []).map(row =>
            '<div style="border-top:1px solid #334155;padding:5px 2px;font-size:10px;"><b>' +
            escapeScenarioText(row.team) + '</b> vs ' + escapeScenarioText(row.opponent) + ': ' +
            escapeScenarioText(row.wins) + '/' + escapeScenarioText(row.matches) + ' wins (' +
            escapeScenarioText(row.win_rate) + '%; ' + escapeScenarioText(row.first_date || "") + ' to ' + escapeScenarioText(row.last_date || "") + ')</div>').join("");
        const checkpoints = (records.checkpoint_states || []).slice(0, 20).map(row =>
            '<div style="border-top:1px solid #334155;padding:5px 2px;font-size:10px;">' +
            escapeScenarioText(row.batting_team) + ' — ' +
            (records.format === "THE_HUNDRED" ? escapeScenarioText(row.checkpoint * 5) + ' balls' : escapeScenarioText(row.checkpoint) + ' overs') +
            ': ' + escapeScenarioText(row.runs_from) + '–' + escapeScenarioText(row.runs_to) + '/' +
            escapeScenarioText(row.wickets) + ' wkts — ' + escapeScenarioText(row.win_rate) + '% wins (' +
            escapeScenarioText(row.matches) + ' matches; ' + escapeScenarioText(row.first_date || "") + ' to ' + escapeScenarioText(row.last_date || "") + '</div>').join("");
        const playerPatterns = (records.player_patterns || []).map(row => {
            const details = row.role === "batter"
                ? (Number(row.centuries || 0) + " centuries, " + Number(row.milestone_50 || 0) + " scores of 50+")
                : (Number(row.five_wicket_hauls || 0) + " five-wicket hauls, " + Number(row.three_wicket_hauls || 0) + " hauls of 3+");
            return '<div style="border-top:1px solid #334155;padding:6px 2px;font-size:10px;">' +
                '<b>' + escapeScenarioText(row.player) + '</b> (' + escapeScenarioText(row.role) + ') — ' +
                escapeScenarioText(row.team) + ' vs ' + escapeScenarioText(row.opponent) + ': ' +
                details + '; ' + escapeScenarioText(row.appearances) + ' qualifying matches; ' + escapeScenarioText(row.history_scope || 'historical record') + '; team result ' + escapeScenarioText(row.team_wins) + 'W/' +
                escapeScenarioText(row.team_losses) + 'L (' + escapeScenarioText(row.first_date) +
                ' to ' + escapeScenarioText(row.last_date) + ')</div>';
        }).join("");
        return '<details open style="margin-top:12px;border:1px solid #854d0e;border-radius:8px;padding:9px;background:#17130b;">' +
            '<summary style="cursor:pointer;color:#fbbf24;font-weight:bold;">Historical Record Card — separate from AI</summary>' +
            '<p style="font-size:10px;color:#cbd5e1;margin:5px 0;">Past results only; never mixed into AI win probability.</p>' +
            renderBands(records.venue_score_bands, 'Ground first-innings scores') +
            renderBands(records.venue_team_score_bands, 'Teams at this ground') +
            renderBands(records.venue_matchup_score_bands, 'This matchup at this ground') +
            renderBands(records.competition_venue_score_bands, 'This competition at this ground') +
            renderBands(records.competition_venue_team_score_bands, 'This team in this competition at this ground') +
            renderBands(records.competition_venue_matchup_score_bands, 'This matchup in this competition at this ground') +
            (h2h ? '<div style="margin-top:7px;"><b style="color:#fbbf24;">Head-to-head — all grounds</b>' + h2h + '</div>' : '') +
            ((records.competition_head_to_head || []).length ? '<div style="margin-top:7px;"><b style="color:#fbbf24;">Head-to-head — this competition</b>' + records.competition_head_to_head.map(row => '<div style="border-top:1px solid #334155;padding:5px 2px;font-size:10px;">' + escapeScenarioText(row.team) + ' vs ' + escapeScenarioText(row.opponent) + ': ' + escapeScenarioText(row.wins) + '/' + escapeScenarioText(row.matches) + ' wins (' + escapeScenarioText(row.win_rate) + '%; ' + escapeScenarioText(row.first_date || "") + ' to ' + escapeScenarioText(row.last_date || "") + ')</div>').join('') + '</div>' : '') +
            (checkpoints ? '<div style="margin-top:7px;"><b style="color:#fbbf24;">Historical checkpoint situations</b>' + checkpoints + '</div>' : '') +
            (playerPatterns ? '<div style="margin-top:7px;"><b style="color:#fbbf24;">Relevant player milestones — venue, competition and broader format history</b>' + playerPatterns + '</div>' : '') +
            '<p style="font-size:9px;color:#94a3b8;margin-top:7px;">Sample counts are shown; small samples are not guarantees.</p></details>';
    }
    const renderScenarioGroup = (scenarios, heading, openFirst) => {
        if (!Array.isArray(scenarios) || !scenarios.length) return "";
        const checkpoints = [...new Set(scenarios.map(item => Number(item.checkpoint)))].sort((a, b) => a - b);
        const sample = scenarios[0] || {};
        return '<div style="margin-top:10px;"><b style="color:#e9d5ff;">' + heading + '</b>' +
            '<p style="margin:3px 0;color:#94a3b8;font-size:10px;">Batting side: ' + escapeScenarioText(sample.batting_team || "—") + ' | Percentages are batting-side win probability.</p>' +
            checkpoints.map((checkpoint, index) => {
                const rows = scenarios.filter(item => Number(item.checkpoint) === checkpoint);
                const wickets = [...new Set(rows.map(item => Number(item.wickets)))].sort((a, b) => a - b);
                const body = wickets.map(wicket => {
                    const cells = ["q20", "q50", "q80"].map(q => {
                        const item = rows.find(x => Number(x.wickets) === wicket && x.quantile === q);
                        if (!item) return '<td style="padding:4px;color:#64748b;">—</td>';
                        return '<td style="padding:4px;white-space:nowrap;">' +
                            escapeScenarioText(item.runs) + ' / ' +
                            escapeScenarioText(item.batting_team_probability) + '%</td>';
                    }).join("");
                    return '<tr style="border-top:1px solid #334155;"><td style="padding:4px;">' + wicket + '</td>' + cells + '</tr>';
                }).join("");
                return '<details ' + (openFirst && index === 0 ? "open" : "") +
                    ' style="margin-top:6px;background:#0f172a;border-radius:6px;padding:6px;">' +
                    '<summary style="cursor:pointer;color:#cbd5e1;">' + checkpoint + ' overs checkpoint</summary>' +
                    '<div style="overflow-x:auto;"><table style="width:100%;border-collapse:collapse;font-size:10px;margin-top:6px;">' +
                    '<thead><tr style="color:#94a3b8;"><th style="text-align:left;padding:4px;">Wkts</th><th>Q20 runs / win%</th><th>Q50 runs / win%</th><th>Q80 runs / win%</th></tr></thead>' +
                    '<tbody>' + body + '</tbody></table></div></details>';
            }).join("") + '</div>';
    };

    let html = title +
        '<p style="margin:5px 0;color:#94a3b8;font-size:10px;">Separate from the existing Colab-trained model. Probabilities are estimates.</p>' +
        (payload.toss?.winner ? '<p style="margin:4px 0;color:#cbd5e1;font-size:10px;">Confirmed toss: ' +
        escapeScenarioText(payload.toss.winner) + ' elected to ' + escapeScenarioText(payload.toss.decision === "bat" ? "bat" : "field") + '.</p>' : '');
    html += '<p style="margin:7px 0;color:#94a3b8;">Live score is not read by this model. Enter a completed-over score below for a manual prediction.</p>';
    html += renderHistoricalRecords(payload.historical_records);
    html += renderScenarioGroup(payload.first_innings_scenarios, "First-innings precomputed scenarios", true);
    html += renderScenarioGroup(payload.chase_scenarios, "Target-based chase scenarios" + (payload.target ? " (Target " + payload.target + ")" : ""), false);
    if (!payload.first_innings_scenarios?.length && !payload.chase_scenarios?.length) {
        html += '<p style="margin:7px 0;color:#fbbf24;">Is match ke liye required historical scenario sample abhi available nahi.</p>';
    }
    root.innerHTML = html;
}

// ==========================================
// MAIN PREDICTION MODAL LOGIC
// ==========================================
async function openPredictModal(t1, t2, venue, type, matchId, startTime, isLiveMatch, city, country, competitionTitle = '', venueTimezoneHint = '', venueMeta = {}, matchContext = {}, predictionData = {}, match = {}) {
    // Load provider aliases before resolving snapshot keys, Urdu names, or captains.
    await ensureCricketTeamAliases();
    document.getElementById('prediction-modal').style.display = 'flex';
    document.getElementById('modal-match-name').innerText = `${t1} vs ${t2} (${type})`;
    document.getElementById('modal-venue').innerText = `🏟️ ${venue}`;
    // Keep a match-scoped reset control inside the prediction detail modal.
    window.__activePredictionModalArgs = [t1, t2, venue, type, matchId, startTime, isLiveMatch, city, country, competitionTitle, venueTimezoneHint, venueMeta, matchContext, predictionData, match];
    let matchRefreshButton = document.getElementById('match-prediction-refresh');
    if (!matchRefreshButton) {
        matchRefreshButton = document.createElement('button');
        matchRefreshButton.id = 'match-prediction-refresh';
        matchRefreshButton.type = 'button';
        matchRefreshButton.style.cssText = 'width:100%;padding:9px;margin:-5px 0 14px;background:#075985;color:#fff;border:1px solid #0ea5e9;border-radius:7px;font-weight:bold;cursor:pointer;';
        document.getElementById('modal-venue').insertAdjacentElement('afterend', matchRefreshButton);
    }
    matchRefreshButton.textContent = '↻ Refresh This Match Prediction';
    matchRefreshButton.disabled = false;
    matchRefreshButton.onclick = async () => {
        const button = document.getElementById('match-prediction-refresh');
        if (button.disabled) return;
        button.disabled = true;
        button.textContent = '↻ Resetting Match Prediction…';
        try {
            // Reset only this match's manual checkpoints; preserve every other match.
            localStorage.removeItem(checkpointManualStorageKey(matchId));
            const decision = document.getElementById('toss-decision');
            if (decision) decision.value = '';
            window.__checkpointManualContext = null;
            window.ilmiTossBaseState = null;
            window.prePred = null;
            const freshArgs = [...(window.__activePredictionModalArgs || [])];
            if (freshArgs.length !== 15) throw new Error('Match prediction context is unavailable');
            freshArgs[13] = { ...(freshArgs[13] || {}), actual_toss: null };
            window.__activePredictionModalArgs = freshArgs;
            await openPredictModal(...freshArgs);
        } catch (error) {
            console.error('Match prediction reset failed', error);
            button.disabled = false;
            button.textContent = '↻ Refresh This Match Prediction';
        }
    };
    renderCheckpointScenarioPanel(match, t1, t2);
    document.getElementById('post-toss-area').style.display = 'none';
    document.getElementById('ilmi-area').style.display = 'none'; 
    window.ilmiTossBaseState = null;
    document.getElementById('toss-winner').innerHTML = `<option value="">Select actual toss winner</option><option value="${t1}">${t1}</option><option value="${t2}">${t2}</option>`;
    const actualToss = predictionData.actual_toss || null;
    if (actualToss?.winner && [t1, t2].includes(actualToss.winner)) {
        document.getElementById('toss-winner').value = actualToss.winner;
    }
    if (actualToss?.decision && ['bat', 'field'].includes(actualToss.decision)) {
        document.getElementById('toss-decision').value = actualToss.decision;
    }
    const tossWinnerSelect = document.getElementById('toss-winner');
    const tossDecisionSelect = document.getElementById('toss-decision');
    const postTossButton = document.getElementById('get-prediction-btn');
    const refreshPostTossButton = () => {
        const ready = Boolean(getPostTossPredictionKey(tossWinnerSelect.value, t1, t2, tossDecisionSelect.value));
        postTossButton.disabled = !ready;
        postTossButton.textContent = ready ? "Calculate Post-Toss Impact" : "Select actual toss details first";
        postTossButton.style.background = ready ? "#00ffcc" : "#475569";
        postTossButton.style.color = ready ? "#000" : "#cbd5e1";
        postTossButton.style.cursor = ready ? "pointer" : "not-allowed";
    };
    tossWinnerSelect.onchange = refreshPostTossButton;
    tossDecisionSelect.onchange = refreshPostTossButton;
    refreshPostTossButton();

    // --- NAME MAPPING FOR AI ---
    let modelT1 = canonicalCricketTeamName(t1);
    let modelT2 = canonicalCricketTeamName(t2);

    // 1. AI PRE-TOSS CALCULATION
    let preDiv = document.getElementById('pre-toss-result');
    preDiv.innerText = "Calculating Neutral Baseline...";
    window.prePred = null;

    try {
        const pred = { success: Boolean(predictionData.pre), predictions: predictionData.pre || {}, is_default: Boolean(predictionData.is_default) };
        
        if (pred.success) {
            window.prePred = pred.predictions; 
            preDiv.innerHTML = `<div style="display:flex; justify-content:space-between;"><span style="color:#00ffcc;">${t1}: <b>${pred.predictions[modelT1]}</b></span><span style="color:#ff4d4d;">${t2}: <b>${pred.predictions[modelT2]}</b></span></div>`;
            if (actualToss?.winner && actualToss?.decision) {
                preDiv.innerHTML += `<p style="color:#22c55e;font-size:11px;margin-top:5px;">Verified provider toss: ${actualToss.winner} won and elected to ${actualToss.decision === 'bat' ? 'bat' : 'field'}. Post-toss controls pre-filled.</p>`;
            }
            if (/\b(?:ilt20|international league t20)\b/i.test(String(competitionTitle || ""))) {
                preDiv.innerHTML += `<p style="color:#fbbf24;font-size:11px;margin-top:7px;">ILT20 note: is season ke liye dedicated model calibration verify nahi hui. Is prediction ko estimate samjhein; confirmed XI aur player availability abhi model inputs nahi hain.</p>`;
            }
            
            if (type === "T10" && pred.is_default) {
                preDiv.innerHTML += `<p style="color:#fbbf24;font-size:10px;margin-top:5px;">⚠️ T10 ke liye dedicated trained AI model abhi available nahi. Yeh estimate Elo team ratings par based hai, is liye confidence limited hai.</p>`;
            } else if (pred.is_default) {
                preDiv.innerHTML += `<p style="color:#fbbf24;font-size:10px;margin-top:5px;">⚠️ Trained AI prediction unavailable; Elo fallback estimate shown.</p>`;
            }

            if (!isLiveMatch) {
                let p1 = parseFloat(pred.predictions[modelT1]), p2 = parseFloat(pred.predictions[modelT2]);
                let winner = p1 > p2 ? t1 : t2;
                savePrediction(matchId, t1, t2, winner, Math.max(p1, p2), match);
            }
        }
    } catch (e) { preDiv.innerText = "Error loading prediction."; }

    // 3. POST-TOSS AI CALCULATION
    document.getElementById('get-prediction-btn').onclick = async () => {
        const tw = tossWinnerSelect.value;
        const td = tossDecisionSelect.value;
        let postDiv = document.getElementById('prediction-result');
        
        document.getElementById('post-toss-area').style.display = 'block';
        postDiv.innerHTML = "Calculating Post-Toss Impact...";

        const predictionKey = getPostTossPredictionKey(tw, t1, t2, td);
        if (!predictionKey) {
            postDiv.innerText = "Actual toss winner aur decision select karein. Default toss prediction nahi banayi jayegi.";
            return;
        }

        try {
            const pred = { success: Boolean(predictionData.post_toss?.[predictionKey]), predictions: predictionData.post_toss?.[predictionKey] || {} };
            if (pred.success) {
                const p1 = pred.predictions[modelT1], p2 = pred.predictions[modelT2];
                if (p1 == null || p2 == null || !Number.isFinite(parseFloat(p1)) || !Number.isFinite(parseFloat(p2))) {
                    postDiv.innerText = "Post-Toss prediction values unavailable for this toss selection. Please verify the selected toss winner and decision.";
                    return;
                }
                let html = `<div style="display:flex; justify-content:space-between; margin-bottom:10px;"><span style="color:#00ffcc;">${t1}: <b>${p1}</b></span><span style="color:#ff4d4d;">${t2}: <b>${p2}</b></span></div>`;
                
                if (!isLiveMatch) {
                    let n1 = parseFloat(p1), n2 = parseFloat(p2);
                    savePrediction(matchId, t1, t2, (n1 > n2 ? t1 : t2), Math.max(n1, n2), match);
                }

                if (window.prePred) {
                    const preP1 = window.prePred[modelT1];
                    const preP2 = window.prePred[modelT2];
                    const d1 = (parseFloat(p1) - parseFloat(preP1)).toFixed(1);
                    const d2 = (parseFloat(p2) - parseFloat(preP2)).toFixed(1);
                    html += `<div style="font-size:12px; border-top:1px solid #334155; padding-top:10px;">Toss Impact:</div>
                             <div style="display:flex; justify-content:space-between; font-size:12px;">
                                <span style="color:${d1>0?'#22c55e':(d1<0?'#ef4444':'#94a3b8')}">${t1} (${d1>0?'+':''}${d1}%)</span>
                                <span style="color:${d2>0?'#22c55e':(d2<0?'#ef4444':'#94a3b8')}">${t2} (${d2>0?'+':''}${d2}%)</span>
                             </div>`;
                }
                postDiv.innerHTML = html;
            } else {
                postDiv.innerText = "Post-Toss prediction is unavailable for this toss winner/decision. Please try the other toss option.";
            }
        } catch (e) { postDiv.innerText = "Error calculating impact."; }
    };

    // 2. ILMI CALCULATION
    document.getElementById('ilmi-area').style.display = 'block';
    let ilmiDiv = document.getElementById('ilmi-content');
    // Ilmi Insight remains available for domestic fixtures too. Team/venue/captain
    // mapping checks below show a specific prompt if any input needs completion.
    ilmiDiv.innerHTML = "Calculating Ilmi Insight...";

    const matchInstant = new Date(Number(startTime) * 1000);
    if (!Number.isFinite(matchInstant.getTime())) {
        ilmiDiv.innerHTML = '<div style="color:#fbbf24;">Match ka valid start time available nahi; Ilmi calculation roki gayi hai.</div>';
        return;
    }

    // Resolve this ground globally: prefer feed coordinates, otherwise geocode city/venue.
    const venueLocation = await resolveVenueLocation(city, country, venue, venueMeta, venueTimezoneHint, matchContext);
    const resolvedVenueTimezone = resolveGroundTimezone(venueLocation, venueTimezoneHint);
    if (!venueLocation || !resolvedVenueTimezone) {
        console.warn('Ilmi ground location/timezone resolution failed', { city, country, venue, venueMeta });
        ilmiDiv.innerHTML = '<div style="color:#fbbf24;">Is ground ki location/timezone verify nahi ho saki. Sahi local date aur Maghrib ke liye venue data zaroori hai.</div>';
        return;
    }
    console.info('Ilmi ground location resolved', { venue, city, country, ...venueLocation });
    const venueDateParts = getDatePartsInTimezone(matchInstant, resolvedVenueTimezone);
    const venueDateApi = `${venueDateParts.day}-${venueDateParts.month}-${venueDateParts.year}`;
    const maghribData = await fetchMaghribTime(venueLocation, venueDateApi);
    const maghribTime = maghribData.maghrib;
    if (!maghribTime) {
        console.error('Ilmi Maghrib verification failed', {
            venue, city, country, date: venueDateApi, coordinates: {
                latitude: venueLocation.latitude, longitude: venueLocation.longitude
            }, timezone: venueLocation.timezone, apiError: maghribData.error
        });
        ilmiDiv.innerHTML = '<div style="color:#fbbf24;">Venue ka Maghrib time verify nahi ho saka. API response ya network error ki tafseel browser console mein record kar di gayi hai. Ghalat date se bachne ke liye Ilmi calculation rok di gayi hai.</div>';
        return;
    }
    const nextIsoForPlanetary = addOneIsoDay(venueDateParts.iso);
    const [nextYearForPlanetary,nextMonthForPlanetary,nextDayForPlanetary] = nextIsoForPlanetary.split("-");
    const nextDayPrayerData = await fetchMaghribTime(venueLocation, `${nextDayForPlanetary}-${nextMonthForPlanetary}-${nextYearForPlanetary}`);
    if (!maghribData.sunrise || !maghribData.sunset || !nextDayPrayerData.sunrise) {
        ilmiDiv.innerHTML = '<div style="color:#fbbf24;">Planetary-hour calculation ke liye venue sunrise, sunset aur next sunrise verify nahi ho sake; Ilmi calculation roki gayi hai.</div>';
        return;
    }

    const matchTimeStr = matchInstant.toLocaleTimeString('en-GB', {
        timeZone: resolvedVenueTimezone, hour12: false, hour: '2-digit', minute: '2-digit'
    });
    const finalGregorianDate = matchTimeStr >= maghribTime
        ? addOneIsoDay(venueDateParts.iso)
        : venueDateParts.iso;
    const hijriReferenceDate = new Date(`${finalGregorianDate}T12:00:00Z`);

    // Use the Umm al-Qura calendar consistently. AlAdhan's default Hijri
    // conversion can differ by one day from Umm al-Qura; do not apply a
    // blanket API adjustment because that would shift unrelated dates too.
    const hijriFormatter = new Intl.DateTimeFormat('en-US-u-ca-islamic-umalqura', {
        timeZone: 'UTC', day: 'numeric', month: 'numeric', year: 'numeric'
    });
    const hijriParts = hijriFormatter.formatToParts(hijriReferenceDate);
    const hijriDay = hijriParts.find(p => p.type === 'day')?.value;
    const hijriMonth = hijriParts.find(p => p.type === 'month')?.value;
    const hijriYear = hijriParts.find(p => p.type === 'year')?.value;
    if (!hijriDay || !hijriMonth || !hijriYear) {
        ilmiDiv.innerHTML = '<div style="color:#fbbf24;">Umm al-Qura Hijri date calculate nahi ho saki; Ilmi calculation rok di gayi hai.</div>';
        return;
    }
    const hijriDateStr = `${numberToUrdu(parseInt(hijriDay, 10))} ${urduMonths[parseInt(hijriMonth, 10) - 1]} ${numberToUrdu(parseInt(hijriYear.replace(' AH', '').replace(' BC', ''), 10))}`;

    // The Ilmi (Islamic) date and weekday both roll over at Maghrib.
    // Use the effective Islamic-day Gregorian date for the displayed Urdu weekday.
    const [ilmiYear, ilmiMonth, ilmiDay] = finalGregorianDate.split("-").map(Number);
    let dayUrdu = urduDays[new Date(Date.UTC(ilmiYear, ilmiMonth - 1, ilmiDay, 12)).getUTCDay()];

    let urduT1 = getUrduTeamName(t1);
    let urduT2 = getUrduTeamName(t2);
    let urduVenue = getUrduVenueName(venue);

    // Never silently calculate Abjad with "unknown" placeholder text.
    const missingIlmiNames = [];
    if (!urduT1) missingIlmiNames.push(t1);
    if (!urduT2) missingIlmiNames.push(t2);
    if (!urduVenue) missingIlmiNames.push(venue || "Venue");
    if (missingIlmiNames.length) {
        ilmiDiv.innerHTML = `<div style="color:#fbbf24;">Ilmi mapping abhi available nahi: ${missingIlmiNames.join(", ")}. Is naam ki Urdu mapping add karni hogi; AI prediction par iska koi asar nahi.</div>`;
    } else {
    
    // --- CAPTAIN LOGIC (Format-wise for International) ---
    let capT1_Name = "";
    let capT2_Name = "";

    const captainFor = name => {
        const rawName = String(name || "").trim();
        const exactName = canonicalCricketTeamName(rawName) || rawName;
        const normalizedName = normalizeIlmiName(exactName);
        const internationalKey = Object.keys(internationalCaptains)
            .find(key => normalizeIlmiName(key) === normalizedName);
        if (internationalKey) {
            // Never silently use a T20 captain for a Test or ODI fixture.
            return internationalCaptains[internationalKey][type === "T10" ? "T20" : type] || "";
        }

        const franchiseKey = Object.keys(teamCaptains)
            .find(key => normalizeIlmiName(key) === normalizedName);
        if (franchiseKey) return teamCaptains[franchiseKey];

        // Never substitute a men's captain for a women's national side.
        return "";
    };
    capT1_Name = captainFor(t1);
    capT2_Name = captainFor(t2);
    const manualUrduCap1 = getIlmiCaptainOverride(t1), manualUrduCap2 = getIlmiCaptainOverride(t2);
    const directoryUrduCap1 = capT1_Name ? (urduCaptains[capT1_Name] || "") : "";
    const directoryUrduCap2 = capT2_Name ? (urduCaptains[capT2_Name] || "") : "";
    const urduCap1 = manualUrduCap1 || directoryUrduCap1;
    const urduCap2 = manualUrduCap2 || directoryUrduCap2;
    if (!urduCap1 || !urduCap2) {
        const missingCaptains = [!urduCap1 ? `${t1} (${type})` : "", !urduCap2 ? `${t2} (${type})` : ""].filter(Boolean);
        ilmiDiv.innerHTML = `<div style="color:#fbbf24;">${type} captain directory entry missing for: ${missingCaptains.join(", ")}. Agar aap ko sahi captain maloom hai to neeche Urdu mein enter karke save karein.</div>` + renderIlmiCaptainEditor(t1,t2,urduCap1,urduCap2);
    } else {

    let baseA = calculateAbjad(urduT1) + calculateAbjad(urduCap1); 
    let baseB = calculateAbjad(urduT2) + calculateAbjad(urduCap2); 
    let contextAdad = calculateAbjad(urduVenue) + calculateAbjad(hijriDateStr) + calculateAbjad(dayUrdu);
    
    let timeDigits = matchTimeStr.replace(':', '');
    let timeAdad = reduceToSingle(parseInt(timeDigits)); 

    let contextMultA = getMultiplier(baseA, contextAdad);
    let contextMultB = getMultiplier(baseB, contextAdad);
    let timeMultA = getMultiplier(baseA, timeAdad);
    let timeMultB = getMultiplier(baseB, timeAdad);

    let finalA = baseA * contextMultA * timeMultA;
    let finalB = baseB * contextMultB * timeMultB;
    let winnerText = finalA > finalB ? t1 : (finalB > finalA ? t2 : "Tie");

    // Save only the existing Ilmi baseline values; the entered toss-time factor is applied separately.
    window.ilmiTossBaseState = {
        team1: t1, team2: t2, baseA, baseB,
        teamAdadA: calculateAbjad(urduT1), teamAdadB: calculateAbjad(urduT2),
        captainAdadA: calculateAbjad(urduCap1), captainAdadB: calculateAbjad(urduCap2),
        contextMultA, contextMultB,
        matchTimeMultA: timeMultA, matchTimeMultB: timeMultB,
        sunrise: maghribData.sunrise, sunset: maghribData.sunset,
        nextSunrise: nextDayPrayerData.sunrise, matchStartTime: matchTimeStr,
        // Planetary weekday ruler follows the Islamic day, which changes at Maghrib.
        weekdayIndex: new Date(Date.UTC(...finalGregorianDate.split("-").map((v,i)=>i===1?Number(v)-1:Number(v)))).getUTCDay()
    };

    let ilmiHtml = `
        <div style="margin-bottom: 10px; font-size: 12px; color: #cbd5e1;">
            🏏 Match Format: <strong style="color:#00ffcc;">${type}</strong><br>
            📅 <span class="urdu-text">${hijriDateStr}</span> | 🗓️ <span class="urdu-text">${dayUrdu}</span>
        </div>
        <div style="font-size: 10px; color: #94a3b8; margin-bottom: 5px;">(Ground Time: ${matchTimeStr} | Maghrib: ${maghribTime})</div>
        <div style="margin:10px 0;padding:9px;border:1px solid #6b4b86;border-radius:7px;background:#120d1b;">
            <label for="ilmi-toss-time" style="display:block;color:#e9d5ff;font-size:12px;margin-bottom:5px;">Exact Toss Time (Venue Local — HH:MM)</label>
            <input id="ilmi-toss-time" type="time" style="width:100%;box-sizing:border-box;padding:8px;background:#0f172a;color:white;border:1px solid #475569;border-radius:5px;">
            <button id="apply-ilmi-toss-time" type="button" style="width:100%;padding:8px;margin-top:7px;background:#7e22ce;color:white;border:0;border-radius:5px;font-weight:bold;cursor:pointer;">Apply Final Ilmi Toss + Planetary Factors</button>
            <div id="ilmi-toss-result" style="margin-top:8px;"></div>
        </div>
        <table style="width: 100%; border-collapse: collapse; margin-top: 10px;">
            <tr>
                <td style="color:#00ffcc; padding: 4px 0;">${t1} <br><span style="font-size:10px;color:#94a3b8;">(${urduCap1 || 'نام دستیاب نہیں'})</span></td>
                <td style="text-align:right; font-weight:bold; color:#00ffcc;">${finalA.toFixed(1)}</td>
            </tr>
            <tr>
                <td style="color:#ef4444; padding: 4px 0;">${t2} <br><span style="font-size:10px;color:#94a3b8;">(${urduCap2 || 'نام دستیاب نہیں'})</span></td>
                <td style="text-align:right; font-weight:bold; color:#ef4444;">${finalB.toFixed(1)}</td>
            </tr>
        </table>
        <div style="text-align: center; margin-top: 10px; color: #d946ef; font-weight: bold; font-size: 14px;">
            🌟 ${winnerText} Ka Pala Bhari Hai!
        </div>
    `;
    ilmiDiv.innerHTML = ilmiHtml + renderIlmiCaptainEditor(t1,t2,urduCap1,urduCap2);
    document.getElementById("apply-ilmi-toss-time")?.addEventListener("click", applyIlmiTossTimeFactor);
    }
    }


}

// Refresh fixtures when the app returns to the foreground, without discarding
// phone-local manual checkpoint records. A short cooldown avoids duplicate requests.
async function refreshCricketMatches(force = false) {
    const now = Date.now();
    if (window.__cricketMatchesRefreshPromise) return window.__cricketMatchesRefreshPromise;
    if (!force && now - Number(window.__cricketMatchesLastRefreshAt || 0) < 30000) return;
    window.__cricketMatchesLastRefreshAt = now;
    const button = document.getElementById('refresh-matches');
    if (button) { button.disabled = true; button.textContent = '↻ Refreshing…'; }
    window.__cricketMatchesRefreshPromise = Promise.resolve()
        .then(() => fetchMatches())
        .finally(() => {
            window.__cricketMatchesRefreshPromise = null;
            const currentButton = document.getElementById('refresh-matches');
            if (currentButton) { currentButton.disabled = false; currentButton.textContent = '↻ Refresh'; }
        });
    return window.__cricketMatchesRefreshPromise;
}
document.addEventListener("DOMContentLoaded", () => { refreshCricketMatches(true); });
document.addEventListener('visibilitychange', () => {
    if (document.visibilityState === 'visible') refreshCricketMatches(false);
});
window.addEventListener('focus', () => refreshCricketMatches(false));

// Keep frontend fixture-scope detection aligned with scripts/checkpoint_scenario_runtime.py.
const CHECKPOINT_INTERNATIONAL_TEAM_NAMES = new Set([
    "afghanistan", "australia", "bangladesh", "canada", "england", "hong kong",
    "india", "ireland", "italy", "kenya", "malaysia", "namibia", "nepal",
    "netherlands", "new zealand", "nigeria", "oman", "pakistan",
    "papua new guinea", "scotland", "singapore", "south africa", "sri lanka",
    "thailand", "uganda", "united arab emirates", "united states of america",
    "united states", "west indies", "zimbabwe", "jersey", "germany", "tanzania",
    "rwanda", "botswana", "malawi", "vanuatu", "fiji", "bermuda",
    "cayman islands", "guernsey", "isle of man", "kuwait", "qatar", "samoa",
    "mozambique", "philippines", "brazil"
]);
function isCheckpointInternationalTeam(value) {
    const normalized = normalizeCricketTeamName(canonicalCricketTeamName(value))
        .split(" ").filter(token => !["women", "woman", "men", "male", "female"].includes(token)).join(" ");
    return CHECKPOINT_INTERNATIONAL_TEAM_NAMES.has(normalized);
}

function checkpointVenueLabel(value) {
    if (value && typeof value === 'object') return String(value.name || value.venue_name || value.ground_name || value.title || value.short_name || '').trim();
    return String(value || '').trim();
}

function checkpointManualScope(match, matchType, competitionTitle, payload, team1, team2) {
    const venueValue = checkpointVenueLabel(payload?.venue) || checkpointVenueLabel(match?.venue?.name) || checkpointVenueLabel(match?.venue?.venue) ||
        (typeof match?.venue === 'string' ? checkpointVenueLabel(match.venue) : '') ||
        checkpointVenueLabel(match?.ground) || checkpointVenueLabel(match?.ground_name) || checkpointVenueLabel(match?.venue_name) ||
        checkpointVenueLabel(match?.stadium) || checkpointVenueLabel(match?.stadium_name) || '';
    const rawType = String(payload?.format || match?.format_str || match?.match_type ||
        match?.format || match?.match_format || matchType || '').toLowerCase();
    const rawCompetition = String(payload?.competition || competitionTitle ||
        match?.competition?.title || match?.competition?.name ||
        match?.competition_name || match?.league?.name || match?.tournament?.name ||
        match?.series_name || match?.event?.name || '').toLowerCase();
    const payloadTeams = Array.isArray(payload?.teams) ? payload.teams : [];
    const resolvedTeam1 = payloadTeams[0] || team1 || match?.teama?.name || match?.team1?.name || match?.team1 || '';
    const resolvedTeam2 = payloadTeams[1] || team2 || match?.teamb?.name || match?.team2?.name || match?.team2 || '';
    const hasTeams = Boolean(String(resolvedTeam1).trim() && String(resolvedTeam2).trim() &&
        normalizeCricketTeamName(resolvedTeam1) !== normalizeCricketTeamName(resolvedTeam2));
    const hasGround = Boolean(String(venueValue || '').trim());
    const isHundred = payload?.format === 'THE_HUNDRED' ||
        rawCompetition.includes('the hundred') || /the hundred|hundred[- ]ball|100[- ]ball/.test(rawType);
    let fmt = isHundred ? 'THE_HUNDRED' :
        (payload?.format || (/odi|one.?day|50.?over/.test(rawType) ? 'ODI' :
        (/t20|twenty|20.?over/.test(rawType) ? 'T20' : '')));
    const leagues = [
        ['big bash league', ['big bash league', 'big bash', 'bbl']],
        ["women's big bash league", ["women's big bash league", 'women big bash league', 'wbbl', 'wbb']],
        ['bangladesh premier league', ['bangladesh premier league', 'bpl']],
        ['caribbean premier league', ['caribbean premier league', 'cpl']],
        ["women's caribbean premier league", ["women's caribbean premier league", 'women caribbean premier league', 'wcpl']],
        ['indian premier league', ['indian premier league', 'ipl']],
        ['international league t20', ['international league t20', 'ilt20', 'ilt']],
        ['lanka premier league', ['lanka premier league', 'lpl']],
        ['major league cricket', ['major league cricket', 'mlc']],
        ['nepal premier league', ['nepal premier league', 'npl']],
        ['pakistan super league', ['pakistan super league', 'psl']],
        ['sa20', ['sa20', 'south africa20']],
        ["women's premier league", ["women's premier league", 'women premier league', 'wpl']],
        ['t20 blast', ['t20 blast', 'vitality blast']],
        ['t20 blaze', ['t20 blaze', 'blaze']],
        ['charlotte edwards cup', ['charlotte edwards cup', 'cec']],
        ['fairbreak invitational tournament', ['fairbreak invitational', 'fairbreak']],
        ["women's super smash", ["women's super smash", 'women super smash']],
        ['super smash', ['super smash']],
        ["women's t20 blast", ["women's t20 blast", 'women t20 blast']],
        ["women's t20 challenge", ["women's t20 challenge", 'women t20 challenge', 'wtc']],
        ["women's cricket super league", ["women's cricket super league", 'wsl']]
    ];
    const compNorm = rawCompetition.replace(/[^a-z0-9]+/g, ' ').trim();
    const league = leagues.find(([label, aliases]) => aliases.some(alias => {
        const key = alias.replace(/[^a-z0-9]+/g, ' ').trim();
        return compNorm === key || (key.length > 4 && compNorm.includes(key)) ||
            (key.length <= 4 && new RegExp('(^| )' + key.replace(/ /g, '\\s+') + '( |$)').test(compNorm));
    }));
    let competition = String(payload?.competition || '');
    if (isHundred) {
        fmt = 'THE_HUNDRED';
        competition = 'The Hundred';
    } else if (payload?.competition_type) {
        // Trust the backend's shared identity resolver for all verified and
        // cautious fallback categories, including unverified domestic ODI.
        competition = competition || rawCompetition;
    } else if (league) {
        competition = league[0].replace(/\b\w/g, c => c.toUpperCase());
        if (league[0] === 'sa20') competition = 'SA20';
        if (league[0] === 'international league t20') competition = 'International League T20';
        fmt = 'T20_LEAGUE';
    } else if (fmt === 'ODI' &&
        (isCheckpointInternationalTeam(resolvedTeam1) && isCheckpointInternationalTeam(resolvedTeam2) ||
         /international|world cup|icc|asia cup|championship/.test(rawCompetition))) {
        competition = 'International ODI';
    } else if (fmt === 'T20' &&
        (isCheckpointInternationalTeam(resolvedTeam1) && isCheckpointInternationalTeam(resolvedTeam2) ||
         /international|world cup|icc|asia cup/.test(rawCompetition))) {
        competition = 'International T20'; fmt = 'T20I';
    }
    const gender = String(payload?.gender || '').toLowerCase() ||
        (/women|female|womens/.test(rawCompetition + ' ' + String(match?.gender || '') + ' ' + String(resolvedTeam1) + ' ' + String(resolvedTeam2)) ? 'female' : 'male');
    const missing = [];
    if (!hasTeams) missing.push('team names');
    if (!fmt) missing.push('match format');
    if (!hasGround) missing.push('ground/venue');
    const identityMissing = payload?.status === 'missing_match_identity' ||
        payload?.status === 'unsupported_match_conditions' ||
        (Array.isArray(payload?.missing_fields) && payload.missing_fields.length > 0);
    const supported = !identityMissing && !missing.length &&
        (Boolean(payload?.competition_type) || competition === 'International ODI' ||
         competition === 'International T20' || isHundred || Boolean(league) ||
         fmt === 'T20_LEAGUE' || fmt === 'T20I' || fmt === 'ODI');
    return {
        fmt, competition, gender, supported, venue: String(venueValue || '').trim(),
        teams: [String(resolvedTeam1 || '').trim(), String(resolvedTeam2 || '').trim()],
        missing: identityMissing && payload?.missing_fields?.length
            ? payload.missing_fields.map(value => value === 'teams' ? 'team names' : value === 'ground' ? 'ground/venue' : value)
            : missing
    };
}
function checkpointManualStorageKey(matchId) { return 'checkpoint_manual_score_v1:' + String(matchId || 'unknown'); }
async function updateAutomaticInningsForecast(context, firstBattingTeam, tossWinner, tossDecision, panelId, liveState = null) {
    const output = document.getElementById('automatic-innings-forecast-results');
    if (!output) return;
    const targetInput = document.getElementById('forecast-chase-target');
    const chaseTarget = Number(targetInput?.value || 0);
    const requestKey = [context.matchId, firstBattingTeam, tossWinner, tossDecision, chaseTarget, liveState ? JSON.stringify(liveState) : 'pregame'].join('|');
    if (output.dataset.requestKey === requestKey && output.dataset.loaded === 'true') return;
    output.dataset.requestKey = requestKey;
    output.dataset.loaded = 'false';
    output.innerHTML = '<span style="color:#94a3b8;">Automatic innings score estimates calculate ho rahe hain…</span>';
    try {
        if (!window.__checkpointBrowserModelPromise) {
            window.__checkpointBrowserModelPromise = fetch('data/checkpoint_scenario_browser.json', { cache: 'no-cache' })
                .then(response => { if (!response.ok) throw new Error('Browser model file unavailable'); return response.json(); })
                .then(model => { if (model.model_type !== 'checkpoint_scenario_browser_numeric_v1') throw new Error('Browser model version mismatch'); return model; });
        }
        const bundle = await window.__checkpointBrowserModelPromise;
        if (!bundle.innings_score_projection) throw new Error('Both-innings score projection model is not published yet');
        const checkpoints = context.fmt === 'ODI' ? [10,20,30,40,50] : (context.fmt === 'THE_HUNDRED' ? [5,10,15,20] : [6,10,15,20]);
        const rawVenue = String(context.venue || context.match?.venue?.name || context.match?.venue || context.match?.ground?.name || context.match?.ground_name || '').trim();
        if (!window.__checkpointGroundRegistryPromise) {
            window.__checkpointGroundRegistryPromise = fetch('data/grounds.json', { cache: 'force-cache' })
                .then(response => response.ok ? response.json() : null)
                .then(data => Array.isArray(data?.grounds) ? data.grounds : [])
                .catch(() => []);
        }
        const groundRegistry = await window.__checkpointGroundRegistryPromise;
        const venue = window.CatBoostJsonRuntime.normalizeVenueName(rawVenue, groundRegistry) || rawVenue;
        const season = String(context.match?.season || (context.match?.timestamp_start ? new Date(Number(context.match.timestamp_start) * 1000).getUTCFullYear() : new Date().getUTCFullYear()));
        const canonical = value => typeof canonicalCricketTeamName === 'function' ? (canonicalCricketTeamName(value) || value) : value;
        const first = canonical(firstBattingTeam);
        const secondRaw = firstBattingTeam === context.team1 ? context.team2 : context.team1;
        const second = canonical(secondRaw), toss = canonical(tossWinner);
        const base = { fmt: context.fmt, gender: context.gender, competition: context.competition, venue, season, toss_decision: tossDecision, toss_winner: toss };
        const makeRows = (innings, batting, bowling, target) => {
            const state = liveState && Number(liveState.innings) === innings ? liveState : null;
            let floor = state ? Number(state.runs || 0) : 0;
            return checkpoints.map(checkpoint => {
                const recorded = manualScoreRecords.find(item => Number(item.innings) === innings && Number(item.checkpoint) === checkpoint);
                if (recorded) return { checkpoint, runs: Number(recorded.runs), status: 'actual', scenarioSamples: 0, scenarioSource: 'manual_actual_score' };
                if (innings === 1 && firstInningsComplete) return { checkpoint, runs: null, status: 'not_entered', scenarioSamples: 0, scenarioSource: 'manual_score_not_entered' };
                if (state && checkpoint < Number(state.checkpoint)) {
                    return { checkpoint, runs: null, status: 'passed', scenarioSamples: 0, scenarioSource: 'completed_checkpoint' };
                }
                if (state && checkpoint === Number(state.checkpoint)) {
                    floor = Math.max(floor, Number(state.runs || 0));
                    return { checkpoint, runs: floor, status: 'actual', scenarioSamples: 0, scenarioSource: 'manual_actual_score' };
                }
                const current = state || { checkpoint: 0, runs: 0, wickets: 0 };
                const p = window.CatBoostJsonRuntime.predictInningsScore(bundle, {
                    ...base, batting_team: batting, bowling_team: bowling, innings,
                    checkpoint: Number(current.checkpoint || 0), target_checkpoint: checkpoint,
                    runs: Number(current.runs || 0), wickets: Number(current.wickets || 0),
                    target: innings === 2 ? target : 0
                });
                floor = Math.max(floor, Math.round(p.predicted_runs));
                return { checkpoint, runs: floor, status: 'forecast',
                    scenarioSamples: p.scenario_sample_matches || 0,
                    scenarioSource: p.scenario_source || 'model_only_sparse_scenario' };
            });
        };
        let manualScoreRecords = [];
        try { const savedScores = JSON.parse(localStorage.getItem(checkpointManualStorageKey(context.matchId)) || '{}'); manualScoreRecords = Array.isArray(savedScores.records) ? savedScores.records : []; } catch (_) {}
        const firstInningsComplete = Number.isInteger(chaseTarget) && chaseTarget > 0;
        const firstRows = makeRows(1, first, second, 0);
        const secondRows = Number.isInteger(chaseTarget) && chaseTarget > 0
            ? makeRows(2, second, first, chaseTarget) : null;
        if (output.dataset.requestKey !== requestKey) return;
        const checkpointUnit = context.fmt === 'THE_HUNDRED' ? 'balls' : 'overs';
        const renderRows = rows => '<div style="display:grid;grid-template-columns:repeat(' + (context.fmt === 'ODI' ? '5' : '4') + ',minmax(0,1fr));gap:5px;">' +
            rows.map(row => '<div style="padding:7px 3px;text-align:center;background:#0b1423;border:1px solid #334155;border-radius:6px;"><small style="color:#94a3b8;">' + (context.fmt === 'THE_HUNDRED' ? row.checkpoint * 5 : row.checkpoint) + ' ' + checkpointUnit + '</small><br><b style="font-size:16px;color:#00ffcc;">' + (row.runs == null ? '—' : row.runs) + '</b><small style="display:block;color:#94a3b8;">' + (row.status === 'actual' ? 'manual actual' : row.status === 'passed' ? 'passed' : row.status === 'not_entered' ? 'not entered' : 'forecast') + '</small><small style="display:block;color:#94a3b8;">hist. ' + row.scenarioSamples + '</small><small style="display:block;color:#64748b;font-size:8px;">' + escapeScenarioText(row.scenarioSource.replace(/_/g, ' ')) + '</small></div>').join('') + '</div>';
        output.innerHTML = '<b style="display:block;color:#7dd3fc;margin-bottom:5px;">1st innings — ' + escapeScenarioText(firstBattingTeam) + '</b>' + renderRows(firstRows) +
            '<b style="display:block;color:#7dd3fc;margin:10px 0 5px;">2nd innings — ' + escapeScenarioText(secondRaw) + '</b>' +
            (secondRows ? renderRows(secondRows) : '<small style="color:#fbbf24;">Pehli innings mukammal hone ke baad target enter karein; phir chase ke automatic score estimates aa jayenge.</small>') +
            '<small style="display:block;margin-top:7px;color:#94a3b8;">Ground identity: ' + escapeScenarioText(venue) + '. Dono innings ke estimates ground + batting team + bowling opponent ke historical scenarios, tournament, toss aur Elo par based hain. Har manual checkpoint par current runs/wickets se remaining innings forecast dobara calculate hota hai. Live API score model input nahi hai.</small>';
        output.dataset.loaded = 'true';
    } catch (error) {
        console.error('Automatic innings score forecast unavailable', error);
        if (output.dataset.requestKey === requestKey) output.innerHTML = '<span style="color:#fbbf24;">Automatic score forecast model abhi load/deploy nahi hua.</span>';
    }
}

function renderManualCheckpointPanel(match, team1, team2, matchType, competitionTitle, matchId) {
    const root = document.getElementById('checkpoint-scenario-area');
    if (!root) return;
    const payload = match?.checkpoint_ai_prediction || {};
    const scope = checkpointManualScope(match, matchType, competitionTitle, payload, team1, team2);
    const context = { match, team1, team2, matchType, competitionTitle, matchId, fmt: scope.fmt, competition: scope.competition, gender: scope.gender, venue: scope.venue };
    window.__checkpointManualContext = context;
    const id = String(matchId || 'unknown').replace(/[^a-zA-Z0-9_-]/g, '_');
    const panelId = 'manual-checkpoint-' + id;
    document.getElementById(panelId)?.remove();
    if (!scope.supported || !scope.fmt) {
        const reason = scope.missing?.length
            ? 'Match identity incomplete: ' + scope.missing.join(', ') + '. API ke available alternate fields resolve nahi hue; ground/team/format guess nahi kiya gaya.'
            : String(payload?.message || 'Is competition/format ke liye verified model route available nahi.');
        root.insertAdjacentHTML('beforeend', '<div id="' + panelId + '" style="margin-top:12px;padding:9px;border:1px solid #475569;border-radius:7px;color:#fbbf24;">Manual AI model: ' + escapeScenarioText(reason) + '</div>');
        return;
    }
    const checkpoints = scope.fmt === 'ODI' ? [10,20,30,40,50] : (scope.fmt === 'THE_HUNDRED' ? [5,10,15,20] : [6,10,15,20]);
    const checkpointUnit = scope.fmt === 'THE_HUNDRED' ? 'balls' : 'overs';
    const options = '<option value="0" hidden>Innings break</option>' + checkpoints.map((v,i) => '<option value="' + v + '"' + (i===0?' selected':'') + '>' + (scope.fmt === 'THE_HUNDRED' ? v * 5 : v) + ' ' + checkpointUnit + '</option>').join('');
    const safe1 = escapeScenarioText(team1), safe2 = escapeScenarioText(team2);
    root.insertAdjacentHTML('beforeend',
        '<div id="' + panelId + '" style="margin-top:12px;padding:10px;border:1px solid #0ea5e9;border-radius:8px;background:#101d2d;">' +
        '<div style="margin-bottom:10px;padding:9px;border:1px solid #0ea5e9;border-radius:7px;background:#0b1423;">' +
        '<b style="color:#7dd3fc;">Automatic Score Forecast — Both Innings</b>' +
        '<p style="margin:4px 0 7px;color:#94a3b8;font-size:10px;">Toss ke baad first batting team select/confirm karein. Pehli innings ka estimate foran; doosri innings ka estimate target enter karne par aayega.</p>' +
        '<label style="display:block;font-size:11px;color:#cbd5e1;margin-bottom:7px;">First innings batting team<select id="forecast-first-batting" style="display:block;width:100%;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;"><option value="' + safe1 + '">' + safe1 + '</option><option value="' + safe2 + '">' + safe2 + '</option></select></label>' +
        '<label style="display:block;font-size:11px;color:#cbd5e1;margin-bottom:7px;">Second innings target (first innings ke baad)<input id="forecast-chase-target" type="number" min="1" step="1" inputmode="numeric" placeholder="Target, e.g. 181" style="display:block;width:100%;box-sizing:border-box;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;"></label>' +
        '<div id="automatic-innings-forecast-results" style="color:#94a3b8;font-size:11px;">Pehle toss winner aur decision select karein.</div></div>' +
        '<b style="color:#7dd3fc;">Manual Score — New AI Model</b>' +
        '<p style="margin:4px 0 9px;color:#94a3b8;font-size:10px;">API live score use nahi hota. Sirf aapka enter kiya hua completed-over score local device par save hoga.</p>' +
        '<div style="display:grid;grid-template-columns:1fr 1fr;gap:8px;">' +
        '<label style="font-size:11px;color:#cbd5e1;">Innings<select id="manual-cp-innings" style="display:block;width:100%;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;"><option value="1">1st innings</option><option value="2">2nd innings</option></select></label>' +
        '<label style="font-size:11px;color:#cbd5e1;">Batting team<select id="manual-cp-batting" style="display:block;width:100%;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;"><option value="' + safe1 + '">' + safe1 + '</option><option value="' + safe2 + '">' + safe2 + '</option></select></label>' +
        '<label style="font-size:11px;color:#cbd5e1;">Completed ' + (scope.fmt === 'THE_HUNDRED' ? 'balls' : 'overs') + '<select id="manual-cp-checkpoint" style="display:block;width:100%;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;">' + options + '</select></label>' +
        '<label style="font-size:11px;color:#cbd5e1;">Runs<input id="manual-cp-runs" type="number" min="0" step="1" inputmode="numeric" placeholder="e.g. 72" style="display:block;width:100%;box-sizing:border-box;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;"></label>' +
        '<label style="font-size:11px;color:#cbd5e1;">Wickets<input id="manual-cp-wickets" type="number" min="0" max="10" step="1" inputmode="numeric" value="0" style="display:block;width:100%;box-sizing:border-box;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;"></label>' +
        '<label id="manual-cp-target-wrap" style="font-size:11px;color:#cbd5e1;display:none;">Target<input id="manual-cp-target" type="number" min="1" step="1" inputmode="numeric" placeholder="First innings target" style="display:block;width:100%;box-sizing:border-box;padding:8px;margin-top:3px;background:#0f172a;color:white;border:1px solid #334155;border-radius:5px;"></label>' +
        '</div><button id="manual-cp-calculate" style="width:100%;margin-top:10px;padding:10px;background:#0284c7;color:white;border:0;border-radius:6px;font-weight:bold;">Calculate New AI Prediction</button>' +
        '<div id="manual-cp-result" style="margin-top:9px;color:#e2e8f0;font-size:12px;"></div>' +
        '<p style="margin:6px 0 0;color:#64748b;font-size:10px;">Saved only on this phone/browser. Clearing app data may erase these scores.</p></div>');
    const inningsEl = document.getElementById('manual-cp-innings');
    const battingEl = document.getElementById('manual-cp-batting');
    const targetWrap = document.getElementById('manual-cp-target-wrap');
    const tossWinnerEl = document.getElementById('toss-winner');
    const tossDecisionEl = document.getElementById('toss-decision');
    const updateOrder = () => {
        targetWrap.style.display = inningsEl.value === '2' ? 'block' : 'none';
        const winner = tossWinnerEl?.value || '', decision = tossDecisionEl?.value || '';
        if (winner && decision) {
            const first = decision === 'bat' ? winner : (winner === team1 ? team2 : team1);
            const forecastBattingEl = document.getElementById('forecast-first-batting');
            if (forecastBattingEl) forecastBattingEl.value = first;
            battingEl.value = inningsEl.value === '1' ? first : (first === team1 ? team2 : team1);
            updateAutomaticInningsForecast(context, forecastBattingEl?.value || first, winner, decision, panelId);
        } else {
            const forecast = document.getElementById('automatic-innings-forecast-results');
            if (forecast) { forecast.dataset.requestKey = ''; forecast.dataset.loaded = 'false'; forecast.innerHTML = 'Pehle toss winner aur decision select karein.'; }
        }
    };
    inningsEl.onchange = () => { updateOrder(); runManualCheckpointPrediction(); };
    const forecastBattingEl = document.getElementById('forecast-first-batting');
    const forecastTargetEl = document.getElementById('forecast-chase-target');
    if (forecastBattingEl) forecastBattingEl.onchange = () => updateAutomaticInningsForecast(context, forecastBattingEl.value, tossWinnerEl?.value || '', tossDecisionEl?.value || '', panelId);
    if (forecastTargetEl) forecastTargetEl.onchange = () => {
        updateAutomaticInningsForecast(context, forecastBattingEl?.value || '', tossWinnerEl?.value || '', tossDecisionEl?.value || '', panelId);
        const targetValue = Number(forecastTargetEl.value);
        if (!Number.isInteger(targetValue) || targetValue < 1 || !tossWinnerEl?.value || !['bat','field'].includes(tossDecisionEl?.value || '')) return;
        const first = tossDecisionEl.value === 'bat' ? tossWinnerEl.value : (tossWinnerEl.value === team1 ? team2 : team1);
        const chasing = first === team1 ? team2 : team1;
        const manualTarget = document.getElementById('manual-cp-target');
        if (manualTarget) manualTarget.value = String(targetValue);
        inningsEl.value = '2'; updateOrder(); battingEl.value = chasing;
        document.getElementById('manual-cp-checkpoint').value = '0';
        document.getElementById('manual-cp-runs').value = '0';
        document.getElementById('manual-cp-wickets').value = '0';
        runManualCheckpointPrediction();
    };
    const manualTargetEl = document.getElementById('manual-cp-target');
    if (manualTargetEl) manualTargetEl.onchange = () => {
        const targetValue = Number(manualTargetEl.value);
        if (!Number.isInteger(targetValue) || targetValue < 1) return;
        const forecastTarget = document.getElementById('forecast-chase-target');
        if (forecastTarget) forecastTarget.value = String(targetValue);
        const first = tossDecisionEl?.value === 'bat' ? tossWinnerEl?.value : (tossWinnerEl?.value === team1 ? team2 : team1);
        inningsEl.value = '2'; updateOrder(); battingEl.value = first === team1 ? team2 : team1;
        document.getElementById('manual-cp-checkpoint').value = '0';
        document.getElementById('manual-cp-runs').value = '0';
        document.getElementById('manual-cp-wickets').value = '0';
        updateAutomaticInningsForecast(context, document.getElementById('forecast-first-batting')?.value || first, tossWinnerEl?.value || '', tossDecisionEl?.value || '', panelId);
        runManualCheckpointPrediction();
    };
    for (const id of ['manual-cp-batting','manual-cp-checkpoint','manual-cp-runs','manual-cp-wickets']) {
        const field = document.getElementById(id);
        if (field) field.onchange = () => runManualCheckpointPrediction();
    }
    if (tossWinnerEl) {
        const previous = tossWinnerEl.onchange;
        tossWinnerEl.onchange = function (...args) {
            if (typeof previous === 'function') previous.apply(this, args);
            updateOrder();
        };
    }
    if (tossDecisionEl) {
        const previous = tossDecisionEl.onchange;
        tossDecisionEl.onchange = function (...args) {
            if (typeof previous === 'function') previous.apply(this, args);
            updateOrder();
        };
    }
    updateOrder();
    try {
        const saved = JSON.parse(localStorage.getItem(checkpointManualStorageKey(matchId)) || '{}');
        if (saved.last) {
            const last = saved.last;
            // Restore toss context together with the saved checkpoint. Without it,
            // the innings-break prediction exits early after an app restart.
            if (tossWinnerEl && last.toss_winner) tossWinnerEl.value = String(last.toss_winner);
            if (tossDecisionEl && ['bat', 'field'].includes(String(last.toss_decision || ''))) tossDecisionEl.value = String(last.toss_decision);
            inningsEl.value = String(last.innings || 1);
            document.getElementById('manual-cp-checkpoint').value = String(Number.isFinite(Number(last.checkpoint)) ? last.checkpoint : checkpoints[0]);
            document.getElementById('manual-cp-runs').value = String(last.runs ?? '');
            document.getElementById('manual-cp-wickets').value = String(last.wickets ?? 0);
            document.getElementById('manual-cp-target').value = String(last.target ?? '');
            const restoredForecastTarget = document.getElementById('forecast-chase-target');
            if (restoredForecastTarget && Number(last.innings) === 2 && Number(last.target) > 0) restoredForecastTarget.value = String(last.target);
            updateOrder(); battingEl.value = last.batting_team || battingEl.value;
            runManualCheckpointPrediction();
        }
    } catch (_) {}
    document.getElementById('manual-cp-calculate').onclick = runManualCheckpointPrediction;
}
async function runManualCheckpointPrediction() {
    const context = window.__checkpointManualContext, result = document.getElementById('manual-cp-result');
    if (!context || !result) return;
    const innings = Number(document.getElementById('manual-cp-innings').value);
    const battingTeam = document.getElementById('manual-cp-batting').value;
    const checkpoint = Number(document.getElementById('manual-cp-checkpoint').value);
    const runs = Number(document.getElementById('manual-cp-runs').value);
    const wickets = Number(document.getElementById('manual-cp-wickets').value);
    const target = Number(document.getElementById('manual-cp-target').value || 0);
    const tossWinner = document.getElementById('toss-winner')?.value || '';
    const tossDecision = document.getElementById('toss-decision')?.value || '';
    const totalOvers = context.fmt === 'ODI' ? 50 : 20;
    const valid = context.fmt === 'ODI' ? [10,20,30,40,50] : (context.fmt === 'THE_HUNDRED' ? [5,10,15,20] : [6,10,15,20]);
    if (!tossWinner || !['bat','field'].includes(tossDecision)) { result.innerHTML = '<span style="color:#fbbf24;">Pehle actual toss winner aur decision select karein.</span>'; return; }
    const runInput = document.getElementById('manual-cp-runs').value.trim();
    const inningsBreakState = innings === 2 && checkpoint === 0 && runs === 0 && wickets === 0 && Number.isInteger(target) && target >= 1;
    if ((!runInput && !inningsBreakState) || (!valid.includes(checkpoint) && !inningsBreakState) || !Number.isInteger(runs) || runs < 0 || !Number.isInteger(wickets) || wickets < 0 || wickets > 10 || (innings === 2 && (!Number.isInteger(target) || target < 1))) {
        result.innerHTML = '<span style="color:#fbbf24;">Completed overs, runs, wickets aur chase target sahi enter karein.</span>'; return;
    }
    const firstBatting = tossDecision === 'bat' ? tossWinner : (tossWinner === context.team1 ? context.team2 : context.team1);
    const expected = innings === 1 ? firstBatting : (firstBatting === context.team1 ? context.team2 : context.team1);
    if (battingTeam !== expected) { result.innerHTML = '<span style="color:#fbbf24;">Batting team toss aur innings order ke mutabiq select karein.</span>'; return; }
    const providerMeta = context.match?.provider_metadata || {};
    const blockedFlags = ['is_dls','dls','revised_target','target_revised','is_super_over','super_over','rain_affected','overs_reduced','shortened_innings','is_abandoned'];
    const blocked = blockedFlags.some(key => {
        const value = context.match?.[key] ?? providerMeta[key];
        return value === true || value === 1 || ['true','yes','1'].includes(String(value || '').toLowerCase());
    });
    const statusText = [context.match?.status,context.match?.status_note,context.match?.status_str,context.match?.result_text].join(' ').toLowerCase();
    if (blocked || /dls|duckworth|super\s+over|revised\s+target|rain[- ]reduced|overs[- ]reduced|abandoned|no\s+result|cancelled|canceled/.test(statusText)) {
        result.innerHTML = '<span style="color:#fbbf24;">DLS, revised, shortened, abandoned ya super-over conditions ke liye naya model prediction nahi deta.</span>'; return;
    }
    const storageKey = checkpointManualStorageKey(context.matchId);
    let saved = {};
    try { saved = JSON.parse(localStorage.getItem(storageKey) || '{}') || {}; } catch (_) { saved = {}; }
    const manual = { innings, batting_team: battingTeam, checkpoint, runs, wickets, target: innings === 2 ? target : null,
        toss_winner: tossWinner, toss_decision: tossDecision, saved_at: new Date().toISOString() };
    saved.records = Array.isArray(saved.records) ? saved.records : [];
    saved.records = saved.records.filter(x => !(x.innings === innings && x.checkpoint === checkpoint));
    saved.records.push(manual); saved.last = manual;
    localStorage.setItem(storageKey, JSON.stringify(saved));
    if (wickets >= 10) {
        result.innerHTML = '<b style="color:#7dd3fc;">Innings complete</b><p>' +
            escapeScenarioText(innings === 2 ? battingTeam + ' all out ho gayi; match result check karein.' : 'First innings all out hai. Target confirm karke second innings ka score enter karein.') +
            '</p><small style="color:#94a3b8;">Completed innings par speculative probability nahi dikhayi jati.</small>'; return;
    }
    if (innings === 2 && (runs >= target || checkpoint >= totalOvers)) {
        result.innerHTML = '<b style="color:#7dd3fc;">Match result state</b><p>' +
            escapeScenarioText(runs >= target ? battingTeam + ' ne target chase kar liya.' : 'Chase ke tamam overs mukammal — actual result check karein.') +
            '</p><small style="color:#94a3b8;">Terminal chase par probability nahi dikhayi jati. Manual score phone par save ho gaya.</small>'; return;
    }
    result.innerHTML = '<span style="color:#94a3b8;">Browser AI model load ho raha hai…</span>';
    try {
        if (!window.__checkpointBrowserModelPromise) {
            window.__checkpointBrowserModelPromise = fetch('data/checkpoint_scenario_browser.json', { cache: 'no-cache' })
                .then(response => { if (!response.ok) throw new Error('Browser model file unavailable'); return response.json(); })
                .then(model => { if (model.model_type !== 'checkpoint_scenario_browser_numeric_v1') throw new Error('Browser model version mismatch'); return model; });
        }
        const bundle = await window.__checkpointBrowserModelPromise;
        const rawVenue = checkpointVenueLabel(context.venue || context.match?.venue?.name || context.match?.venue ||
            context.match?.ground?.name || context.match?.ground || context.match?.ground_name || context.match?.venue_name);
        if (!window.__checkpointGroundRegistryPromise) {
            window.__checkpointGroundRegistryPromise = fetch('data/grounds.json', { cache: 'force-cache' })
                .then(response => response.ok ? response.json() : null)
                .then(data => Array.isArray(data?.grounds) ? data.grounds : [])
                .catch(() => []);
        }
        const groundRegistry = await window.__checkpointGroundRegistryPromise;
        const venue = window.CatBoostJsonRuntime.normalizeVenueName(rawVenue, groundRegistry) || rawVenue;
        const season = String(context.match?.season || (context.match?.timestamp_start ? new Date(Number(context.match.timestamp_start) * 1000).getUTCFullYear() : new Date().getUTCFullYear()));
        const bowlingTeam = battingTeam === context.team1 ? context.team2 : context.team1;
        const canonical = value => typeof canonicalCricketTeamName === 'function' ? (canonicalCricketTeamName(value) || value) : value;
        const modelBattingTeam = canonical(battingTeam), modelBowlingTeam = canonical(bowlingTeam), modelTossWinner = canonical(tossWinner);
        const historical = bundle.validation?.test_metrics || {};
        const historicalMetrics = Number.isFinite(Number(historical.accuracy))
            ? '<p style="margin:5px 0 0;color:#94a3b8;">Historical holdout (not this match): ' +
              Number(historical.states || 0) + ' states | Accuracy ' + (Number(historical.accuracy) * 100).toFixed(1) +
              '% | Log loss ' + Number(historical.log_loss).toFixed(3) +
              ' | Brier ' + Number(historical.brier_score).toFixed(3) + '</p>'
            : '';
        const prediction = window.CatBoostJsonRuntime.predictCheckpoint(bundle, {
            fmt: context.fmt, gender: context.gender, competition: context.competition, venue,
            batting_team: modelBattingTeam, bowling_team: modelBowlingTeam, season, toss_decision: tossDecision,
            toss_winner: modelTossWinner, innings, checkpoint, runs, wickets, target: innings === 2 ? target : 0
        });
        const history = prediction.history || {};
        const samples = [history.batting, history.bowling, history.venue].map(x => Number(x?.sample_matches || 0));
        const exactProfiles = [history.batting, history.bowling, history.venue].every(x => x?._profile_source === 'team/opponent/venue');
        const confidence = samples.some(x => x < 8) ? 'Limited' : (exactProfiles && samples.every(x => x >= 30) ? 'Strong' : 'Moderate');
        const requiredRate = innings === 2 && checkpoint < totalOvers ? ((target - runs) / (totalOvers - checkpoint)).toFixed(2) : null;
        const forecastFirstBatting = tossDecision === 'bat' ? tossWinner : (tossWinner === context.team1 ? context.team2 : context.team1);
    if (innings === 2) {
        const forecastTarget = document.getElementById('forecast-chase-target');
        if (forecastTarget) forecastTarget.value = String(target);
    }
    updateAutomaticInningsForecast(context, forecastFirstBatting, tossWinner, tossDecision,
        'manual-checkpoint-' + String(context.matchId || 'unknown').replace(/[^a-zA-Z0-9_-]/g, '_'), manual);
    result.innerHTML = '<div style="border:1px solid #334155;border-radius:7px;padding:9px;background:#0b1423;">' +
            '<b style="color:#7dd3fc;">' + (inningsBreakState ? 'Team prediction at innings break' : 'New AI Model — Manual checkpoint') + '</b>' +
            '<div style="display:flex;justify-content:space-between;gap:8px;margin-top:8px;"><span>' + escapeScenarioText(battingTeam) +
            '<br><b style="font-size:19px;color:#00ffcc;">' + prediction.batting_team_probability.toFixed(2) + '%</b></span>' +
            '<span style="text-align:right;">' + escapeScenarioText(bowlingTeam) +
            '<br><b style="font-size:19px;color:#fb7185;">' + prediction.bowling_team_probability.toFixed(2) + '%</b></span></div>' +
            '<p style="margin:7px 0 0;color:#cbd5e1;">Score: ' + runs + '/' + wickets + ' after ' + (context.fmt === 'THE_HUNDRED' ? checkpoint * 5 : checkpoint) +
            (context.fmt === 'THE_HUNDRED' ? ' balls' : ' overs') + ' | Rate ' + (checkpoint > 0 ? (runs / checkpoint).toFixed(2) : '—') + (context.fmt === 'THE_HUNDRED' ? ' per 5-ball set' : '') + (innings === 2 ? ' | Target ' + target + ' | Required rate ' + requiredRate : '') + '</p>' +
            '<p style="margin:5px 0 0;color:#94a3b8;">Elo-implied batting probability: ' + prediction.elo_batting_probability.toFixed(2) +
            '% | Elo points (bat/bowl): ' + prediction.batting_elo_points.toFixed(1) + '/' + prediction.bowling_elo_points.toFixed(1) +
            ' | History confidence: ' + confidence + ' | Samples (bat/bowl/venue): ' + samples.join('/') + '</p>' +
            historicalMetrics +
            '<small style="color:#64748b;">Manual input saved on this device. Model probabilities are estimates, not guarantees.</small></div>';
    } catch (_) {
        result.innerHTML = '<span style="color:#fbbf24;">Browser model abhi available nahi. Score phone par save ho gaya; model file publish hone ke baad dobara Calculate karein.</span>';
    }
}
(function installManualCheckpointPanel() {
    const original = window.openPredictModal;
    if (typeof original !== 'function' || original.__manualCheckpointWrapped) return;
    const wrapped = async function (...args) {
        const result = await original.apply(this, args);
        const [team1, team2, , matchType, matchId, , , , , competitionTitle, , , , , match] = args;
        renderManualCheckpointPanel(match || {}, team1, team2, matchType, competitionTitle, matchId);
        return result;
    };
    wrapped.__manualCheckpointWrapped = true;
    window.openPredictModal = wrapped;
})();
