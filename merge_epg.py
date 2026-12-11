#!/usr/bin/env python3
"""
合并days/目录下所有日期EPG文件到完整EPG文件

由GitHub Actions工作流调用：
1. 清理days/目录中过期的日期文件
2. 合并所有日期文件为完整的epg.xml
3. 移除没有节目的空频道
"""
import xml.etree.ElementTree as ET
import html
import hashlib
import re
import json
import copy
from datetime import datetime, timedelta, timezone
from collections import OrderedDict
import os
import sys
import glob

HISTORY_DAYS = 7
DAYS_DIR = 'days'
STATS_FILE = 'epg_stats.json'

# 与上次成功合并相比，频道数/节目数允许的最大跌幅；低于该比例视为数据异常，中止发布
MIN_RETAIN_RATIO = 0.6

# 北京时间（中国无夏令时，固定 UTC+8）
# CI 运行在 UTC 环境，直接用 datetime.now() 会导致"今日"判断比北京日期慢一天
CN_TZ = timezone(timedelta(hours=8))

# 频道名前缀匹配前先剥离末尾的 (数字) 副本编号，避免同一频道的多份副本分类不一致
TRAILING_INDEX_RE = re.compile(r'\(\d+\)\s*$')

CATEGORY_ORDER = ['央视', '卫视', '4K超高清', '专区', '付费', '国际', '港澳台', '少数民族语', '北京', '天津', '上海', '重庆', '河北', '山西', '辽宁', '吉林', '黑龙江', '江苏', '浙江', '安徽', '福建', '江西', '山东', '河南', '湖北', '湖南', '广东', '海南', '四川', '贵州', '云南', '陕西', '甘肃', '青海', '内蒙古', '广西', '西藏', '宁夏', '新疆', '地方', '其他']

CATEGORY_RULES = OrderedDict([
    ('央视', [
        # 数据源用紧凑命名（CCTV1），也兼容旧的 CCTV-1 / CCTV-1 综合
        # ^CCTV$ 用于剥离 4K/8K 后的裸 CCTV（如 CCTV4K -> CCTV + 4K超高清）
        r'^CCTV$', r'^CCTV-?\d{1,2}\+?$', r'^CCTV-\d{1,2} ', r'^中国中央', r'^中央电视台',
        r'^中国电影频道$',
    ]),
    ('卫视', [
        r'^.{2,3}卫视$', r'^.{2,3}卫视-', r'^东方卫视国际',
        r'^内蒙古卫视（蒙语）$',
    ]),
    # 4K/8K 不再作为排他分类：匹配前剥离 4K/8K/超高清，再在 classify_channel_multi 中叠加
    ('专区', [
        # 轮播/专区类点播频道
        r'专区', r'^轮播', r'^红色轮播$', r'^经典卡通台$', r'^精选.*台$', r'专场$',
        r'^iHOT', r'^体育\d+台$',
        # 仅匹配不带「爱尔达」前缀的 体育MAX1-4台；爱尔达体育MAX 维持港澳台
        r'^体育MAX\d+台$', r'^四大名著剧场$',
        r'^城市剧场$', r'^黄金八点档$',
    ]),
    ('付费', [
        # 带中文后缀的 CCTV 付费频道（CCTV兵器科技 等）；纯数字的 CCTV1 归央视
        r'^CHC', r'^CCTV(?!-?\d)', r'^金鹰卡通$', r'^卡酷少儿$', r'^精彩影视$', r'^都市剧场$',
        r'^金鹰纪实$', r'^北京纪实科教$', r'^法治天地$', r'^中国教育', r'^CETV', r'^中学生$',
        r'^求索纪录$', r'^求索动物$', r'^求索科学$', r'^求索生活$',
        r'^游戏风云$', r'^生活时尚$', r'^动漫秀场$', r'^东方财经$',
        r'^卡酷', r'^求索', r'^戏曲', r'^经典电影', r'^美亚电影', r'^罪案',
        r'^睛彩', r'^中国天气$', r'^卫生健康$',
        r'^财富天下$', r'^中国交通$', r'^乐游$', r'^快乐垂钓$', r'^四海钓鱼$',
        r'^文物宝库$', r'^梨园$', r'^武术世界$', r'^汽摩$', r'^海洋频道$',
        r'^环球旅游$', r'^生态环境$', r'^茶$', r'^金色学堂$', r'^金色$', r'^书画$',
        r'^优漫卡通$', r'^新动漫$', r'^嘉佳卡通$', r'^优优宝贝$', r'^中华特产$',
        r'^重温经典影视$', r'^重温经典频道$', r'^居家购物$', r'^风云音乐$', r'^风云剧场$', r'^第一剧场$',
        r'^怀旧剧场$', r'^世界地理$', r'^发现之旅$', r'^老故事$', r'^兵器科技$',
        r'^女性时尚$', r'^摄影频道$', r'^天翼高清$', r'^书画频道$', r'^国学频道$',
        r'^戏曲频道$', r'^音乐频道$', r'^电影频道$', r'^电视指南$',
        r'^天元围棋$', r'^环球奇观$', r'^现代女性$', r'^中医药$', r'^国学$',
        r'^多彩文体$', r'^聚鲨环球精选$', r'^趯球$',
        r'^HBO', r'^CINEMAX', r'^HISTORY$', r'^HITS',
        r'^beIN SPORTS', r'^中国功夫$', r'^军旅剧场$', r'^冬奥纪实$',
        r'^云上电影院$',
        r'^哈哈炫动$', r'^哒啵电竞$', r'^哒啵赛事$', r'^咪咕足球$',
        r'^咪咕体育$', r'^劲爆体育$', r'^熊猫TV$', r'^熊猫频道',
        r'^炫舞未来$', r'^睛彩广场舞$', r'^睛彩竞技$', r'^睛彩篮球$',
        r'^睛彩青少$', r'^魅力足球$', r'^证券资讯$', r'^第一财经$',
        r'^军事评论$', r'^军事$', r'^戏曲$', r'^岭南戏曲$', r'^潮妈辣婆$',
        r'^中视购物$', r'^优购物$', r'^好享购物$', r'^央广购物$', r'^时尚购物$',
        r'^星空购物$', r'^购物精选$',
        r'^早期教育$', r'^好学生$', r'^纪实科教$', r'^fun探索娱乐(?:台|频道)?$',
        r'^NewTV', r'^IPTV', r'^高尔夫网球',
        r'^淘[BABY剧场娱乐电影]', r'^爱(体育|大剧|生活|电影|综艺)$',
        r'^光影$', r'^动作影院$', r'^古装剧场$', r'^家庭剧场$', r'^家庭影院$',
        r'^喜剧影院$', r'^武侠剧场$', r'^热播剧场$', r'^欢笑剧场$',
        r'^新片放映厅$', r'^新视觉$', r'^星影$',
        r'^西部电影$', r'^红色影院$', r'^美亚电影$',
        r'^经典电影$', r'^经典香港电影$', r'^经典动画大集合$',
        r'^少儿动画$', r'^动画$', r'^武术$', r'^足球$',
        r'^相声小品$', r'^音乐现场$', r'^鉴赏$', r'^墨宝$',
        r'^地理$', r'^解密$', r'^英语教室$', r'^玩具益智$',
        r'^萌宠TV$', r'^魅力时尚$', r'^美妆$', r'^美人$',
        r'^收视指南$', r'^精选$',
        r'^体坛名栏汇$', r'^赛事最经典$', r'^最强综艺趴$',
        r'^怡伴健康$', r'^全纪实$', r'^五星体育$',
        r'^先锋乒羽$', r'^ROCK',
        r'^24小时', r'^和美乡途',
    ]),
    ('国际', [
        r'^CCTV-?4\s*(美洲|欧洲)', r'^中国环球电视网$', r'^CGTN',
        r'^BBC', r'^CNN', r'^CNBC', r'^DW', r'^France 24', r'^NHK',
        r'^CNC', r'^CNA', r'^半岛', r'^亚洲新闻', r'^寰宇新闻$',
        r'^新唐人', r'^Astro', r'^GINX', r'^SUPERÉCRAN', r'^TéLéTOON|^TELETOON',
        r'^ASSEMBL|^TVA',
        r'^动物星球$', r'^Discovery',
        # 常见国际频道（不含中文台名的）、以及各国主流台
        r'^(ABC|CBS|NBC|FOX|ESPN|NBA|NHL|MLB|AMC|AFN|TNT|TBS|USA|STARZ|SHOWTIME)',
        r'^(Sky|BT Sport|Eurosport|DAZN|Fight Sports|Golf|Motorsport)',
        r'^(TRACE|MTV|VH1|Nickelodeon|Cartoon Network|Disney|AXN|Sony|Animax)',
        r'^(Al Jazeera|Aljazeera|Arirang|KBS|MBC|SBS|TV Asahi|Fuji TV|WOWOW|NHK World)',
        r'^(RT(?![A-Za-z])|Euronews|Bloomberg|Fox News|CNBC World)',
    ]),
    ('港澳台', [
        # 数据源用紧凑/繁体命名，这里统一用前缀匹配，兼容「台/频道」等后缀
        r'^TVB', r'^myTV', r'^NOW', r'^PHOENIX', r'^鳳凰', r'^凤凰',
        r'^中天', r'^三立', r'^爱尔达', r'^愛爾達', r'^无线', r'^無線',
        r'^翡翠台', r'^明珠', r'^澳视', r'^澳門', r'^澳门', r'^民视', r'^民視',
        r'^大爱', r'^华视', r'^華視', r'^娛樂新聞', r'^娱乐新闻', r'^客家',
        r'^靖天', r'^靖洋', r'^非凡', r'^麦卡贝', r'^鏡電視', r'^镜电视',
        r'^龙祥', r'^龍祥', r'^粤语片', r'^粵語片', r'^黄金翡翠', r'^黃金翡翠',
        r'^八大', r'^亚洲剧', r'^亚洲美食', r'^亚洲旅游',
        r'^千禧经典', r'^千禧經典', r'^惊悚悬疑', r'^影迷数位', r'^热播精选',
        r'^烽烟剧场', r'^爱情喜剧', r'^经典剧场', r'^谍战大剧', r'^精品大剧',
        r'^黄金华剧', r'^追剧少女', r'^创世电视', r'^冰火',
        r'^精品(萌宠|体育|综合)$',
        r'^黑莓', r'^HOY', r'^RTHK', r'^龙华', r'^龍華', r'^台视', r'^公视',
        r'^中视', r'^国会频道', r'^采昌', r'^好消息', r'^金光布袋戏',
        r'^SUPER(?!ÉCRAN)', r'^FTV', r'^博斯', r'^原住民族', r'^台湾戏剧',
        r'^华语剧', r'^韩国', r'^韓國', r'^东森', r'^東森', r'^年代', r'^寰宇',
        r'^Viu', r'^互动赛马', r'^HAMI',
    ]),
    ('少数民族语', [
        r'维吾尔语', r'哈萨克语', r'柯尔克孜语', r'蒙古语', r'藏语', r'朝鲜语',
    ]),
    ('地方', [
        # 区县级地方频道（数据源新增的县市/区级台标）
        r'^(临清|乳山|义乌|五莲|任城|兖州|历城|周村|商河|夏津|定陶|岱岳|崂山|平度|张店|招远|昌乐|曲阜|桓台|武城)',
        r'^(沂水|沂源|河东|沾化|泗洪|溧水|宝应|宜兴|江都|江阴|睢宁|赣榆|邳州|邹城|铜山|禹城|胶州|莒县|莱西)',
        r'^(长岛|陵城|鱼台|黄岛|齐河|龙口|潮安|晋江|永嘉|苍南|瑞安|诸暨|镇海|普陀|泰山|东海)',
        # 没有省份/城市前缀的地方台；「都市」在省份匹配之后单独处理
        r'^(吴江|沛县|无棣|惠民|滨城)', r'^黄河电视台', r'^第1商业',
    ]),
])

PROVINCES = ['北京', '天津', '上海', '重庆',
             '河北', '山西', '辽宁', '吉林', '黑龙江',
             '江苏', '浙江', '安徽', '福建', '江西', '山东',
             '河南', '湖北', '湖南', '广东', '海南',
             '四川', '贵州', '云南', '陕西', '甘肃', '青海',
             '内蒙古', '广西', '西藏', '宁夏', '新疆']

# 繁体省份词 -> 现有分类名的整词映射。只匹配完整省份词前缀，不做单字替换，
# 避免把普通频道名中的个别繁体字误改。台湾频道沿用现有「港澳台」分类。
TRADITIONAL_PROVINCE_MAP = {
    '廣東': '广东', '廣西': '广西', '山東': '山东', '浙江': '浙江',
    '江蘇': '江苏', '遼寧': '辽宁', '陝西': '陕西', '貴州': '贵州',
    '雲南': '云南', '福建': '福建', '湖南': '湖南', '湖北': '湖北',
    '河南': '河南', '河北': '河北', '山西': '山西', '安徽': '安徽',
    '江西': '江西', '四川': '四川', '海南': '海南', '黑龍江': '黑龙江',
    '內蒙古': '内蒙古', '寧夏': '宁夏', '新疆': '新疆', '西藏': '西藏',
    '甘肅': '甘肃', '青海': '青海', '天津': '天津', '重慶': '重庆',
    '上海': '上海', '北京': '北京', '臺灣': '港澳台', '台灣': '港澳台',
}

PREFECTURES = {
    '北京': ['北京'],
    '天津': ['天津'],
    '上海': ['上海'],
    '重庆': ['重庆'],
    '河北': ['石家庄', '唐山', '秦皇岛', '邯郸', '邢台', '保定', '张家口',
             '承德', '沧州', '廊坊', '衡水'],
    '山西': ['太原', '大同', '阳泉', '长治', '晋城', '朔州', '晋中',
             '运城', '忻州', '临汾', '吕梁'],
    '辽宁': ['沈阳', '大连', '鞍山', '抚顺', '本溪', '丹东', '锦州',
             '营口', '阜新', '辽阳', '盘锦', '铁岭', '朝阳', '葫芦岛'],
    '吉林': ['长春', '吉林', '四平', '辽源', '通化', '白山', '松原',
             '白城', '延边'],
    '黑龙江': ['哈尔滨', '齐齐哈尔', '牡丹江', '佳木斯', '大庆', '鸡西',
               '双鸭山', '伊春', '七台河', '鹤岗', '绥化', '黑河', '大兴安岭'],
    '江苏': ['南京', '无锡', '徐州', '常州', '苏州', '南通', '连云港',
             '淮安', '盐城', '扬州', '镇江', '泰州', '宿迁'],
    '浙江': ['杭州', '宁波', '温州', '嘉兴', '湖州', '绍兴', '金华',
             '衢州', '舟山', '台州', '丽水'],
    '安徽': ['合肥', '芜湖', '蚌埠', '淮南', '马鞍山', '淮北', '铜陵',
             '安庆', '黄山', '阜阳', '宿州', '滁州', '六安', '宣城',
             '池州', '亳州'],
    '福建': ['福州', '厦门', '莆田', '三明', '泉州', '漳州', '南平',
             '龙岩', '宁德'],
    '江西': ['南昌', '景德镇', '萍乡', '九江', '新余', '鹰潭', '赣州',
             '吉安', '宜春', '抚州', '上饶'],
    '山东': ['济南', '青岛', '淄博', '枣庄', '东营', '烟台', '潍坊',
             '济宁', '泰安', '威海', '日照', '临沂', '德州', '聊城',
             '滨州', '菏泽', '莱芜'],
    '河南': ['郑州', '开封', '洛阳', '平顶山', '安阳', '鹤壁', '新乡',
             '焦作', '濮阳', '许昌', '漯河', '三门峡', '南阳', '商丘',
             '信阳', '周口', '驻马店', '济源'],
    '湖北': ['武汉', '黄石', '十堰', '宜昌', '襄阳', '鄂州', '荆门',
             '孝感', '荆州', '黄冈', '咸宁', '随州', '恩施'],
    '湖南': ['长沙', '株洲', '湘潭', '衡阳', '邵阳', '岳阳', '常德',
             '张家界', '益阳', '郴州', '永州', '怀化', '娄底', '湘西'],
    '广东': ['广州', '深圳', '珠海', '汕头', '佛山', '韶关', '湛江',
             '肇庆', '江门', '茂名', '惠州', '梅州', '汕尾', '河源',
             '阳江', '清远', '东莞', '中山', '潮州', '揭阳', '云浮'],
    '海南': ['海口', '三亚', '三沙', '儋州'],
    '四川': ['成都', '自贡', '攀枝花', '泸州', '德阳', '绵阳', '广元',
             '遂宁', '内江', '乐山', '南充', '眉山', '宜宾', '广安',
             '达州', '雅安', '巴中', '资阳', '阿坝', '甘孜', '凉山'],
    '贵州': ['贵阳', '六盘水', '遵义', '安顺', '毕节', '铜仁',
             '黔西南', '黔东南', '黔南'],
    '云南': ['昆明', '曲靖', '玉溪', '保山', '昭通', '丽江', '普洱',
             '临沧', '楚雄', '红河', '文山', '西双版纳', '大理',
             '德宏', '怒江', '迪庆'],
    '陕西': ['西安', '铜川', '宝鸡', '咸阳', '渭南', '延安', '汉中',
             '榆林', '安康', '商洛'],
    '甘肃': ['兰州', '嘉峪关', '金昌', '白银', '天水', '武威', '张掖',
             '平凉', '酒泉', '庆阳', '定西', '陇南', '临夏', '甘南'],
    '青海': ['西宁', '海东', '海北', '海南', '黄南', '果洛', '玉树', '海西'],
    '内蒙古': ['呼和浩特', '包头', '乌海', '赤峰', '通辽', '鄂尔多斯',
               '呼伦贝尔', '巴彦淖尔', '乌兰察布', '兴安', '锡林郭勒',
               '阿拉善'],
    '广西': ['南宁', '柳州', '桂林', '梧州', '北海', '防城港', '钦州',
             '贵港', '玉林', '百色', '贺州', '河池', '来宾', '崇左'],
    '西藏': ['拉萨', '日喀则', '昌都', '林芝', '山南', '那曲', '阿里'],
    '宁夏': ['银川', '石嘴山', '吴忠', '固原', '中卫'],
    '新疆': ['乌鲁木齐', '克拉玛依', '吐鲁番', '哈密', '昌吉', '博尔塔拉',
             '巴音郭楞', '阿克苏', '克孜勒苏', '喀什', '和田', '伊犁',
             '塔城', '阿勒泰', '石河子', '五家渠', '阿拉尔',
             '图木舒克', '北屯', '铁门关', '双河', '可克达拉',
             '昆玉', '胡杨河', '新星'],
}

MUNICIPAL_PROVINCES = {'北京', '天津', '上海', '重庆'}

# 别名相关性判断时，用于剥离地名前缀，避免「广州综合台」把「爱尔达综合」判成相关
_LOCATION_TOKENS = sorted(
    set(PROVINCES + [city for cities in PREFECTURES.values() for city in cities]),
    key=len, reverse=True,
)

PROVINCE_ALIASES = {
    '内蒙古': ['内蒙'],
    '吉林': ['吉视'],
    '浙江': ['之江', '钱江'],
    '广东': ['珠江', '南方'],
    '湖北': ['葛洲坝'],
    '四川': ['SCTV', 'CDTV'],
    '上海': ['东方影视', '东方电影'],
}

def _match_province(name):
    for prov in PROVINCES:
        if name.startswith(prov):
            return prov
    return None

def _match_traditional_province(name):
    """按完整繁体省份词前缀映射，返回 (现有分类名, 命中的繁体词) 或 None"""
    for token in sorted(TRADITIONAL_PROVINCE_MAP, key=len, reverse=True):
        if name.startswith(token):
            return TRADITIONAL_PROVINCE_MAP[token], token
    return None

def _match_prefecture(name):
    for prov, cities in PREFECTURES.items():
        for city in cities:
            if name.startswith(city):
                return prov, city
    return None

# 匹配前统一剥离末尾的画质标记：高清/超清/HD（兼容「高清版」）。
# 4K/8K/超高清 不作为排他分类，单独检测后叠加到「4K超高清」。
QUALITY_SUFFIX_RE = re.compile(r'(?:\s*(?:高清|超清)(?:版)?|\s*HD)+\s*$', re.I)
UHD_MARKER_RE = re.compile(r'4K|8K|超高清', re.I)

def _base_name(name):
    """返回用于分类的基础名称：去掉副本编号、4K/8K/超高清和末尾高清标记"""
    raw = TRAILING_INDEX_RE.sub('', str(name or '')).strip()
    raw = UHD_MARKER_RE.sub('', raw)
    raw = QUALITY_SUFFIX_RE.sub('', raw)
    return re.sub(r'\s+', ' ', raw).strip()

def _match_candidates(base_name):
    """规则匹配候选：保留空格 + 去掉全部空格，兼顾 beIN SPORTS / New TV科教"""
    spaced = base_name.lower()
    compact = re.sub(r'\s+', '', spaced)
    return (spaced,) if compact == spaced else (spaced, compact)

def _has_uhd(text):
    return bool(re.search(r'4K|8K|超高清', str(text or ''), flags=re.I))

def classify_channel(name):
    base = _base_name(name)
    if not base:
        return '其他'
    candidates = _match_candidates(base)
    for category, patterns in CATEGORY_RULES.items():
        for pattern in patterns:
            for candidate in candidates:
                if re.search(pattern, candidate, re.I):
                    return category
    prov = _match_province(base)
    if prov:
        rest = base[len(prov):]
        if rest.startswith('卫视'):
            return '卫视'
        return prov
    trad_prov = _match_traditional_province(base)
    if trad_prov:
        prov_name, token = trad_prov
        rest = base[len(token):]
        if prov_name != '港澳台' and rest.startswith('衛視'):
            return '卫视'
        return prov_name
    base_lower = base.lower()
    for prov, aliases in PROVINCE_ALIASES.items():
        for alias in aliases:
            if base_lower.startswith(alias.lower()):
                return prov
    pref_result = _match_prefecture(base)
    if pref_result:
        return pref_result[0]
    if base.startswith('上视'):
        return '上海'
    # 「都市」放在省份/城市匹配之后，避免上海都市、常州都市等被抢到地方
    if base.endswith('都市'):
        return '地方'
    # 纯英文/数字台名基本是海外频道（ABC、FOXSEATTLE 等）
    # 但 TVB/NOW/SCTV/CDTV 这类是港台或内地台的罗马字台标，不能算国际
    if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 '&+\.\-/()\[\]!:]*", base) and not re.match(
            r'^(TVB|myTV|NOW|PHOENIX|SCTV|CDTV)', base, re.I):
        return '国际'
    return '其他'

def _norm_alias(alias):
    """别名常用于「高清/4K」等变体，归一化后再判断，避免把变体当成别的分类"""
    a = TRAILING_INDEX_RE.sub('', str(alias)).strip().replace(' ', '')
    return re.sub(r'(\s*(高清|超高清|超清|4K|8K|HD)\s*)+$', '', a, flags=re.I)

# 别名相关判断用的常见繁体字映射，只用于比对，不改页面展示
TRAD_TO_SIMP_CHARS = str.maketrans({
    '電': '电', '視': '视', '臺': '台', '綜': '综', '頻': '频',
    '記': '记', '錄': '录', '華': '华', '龍': '龙', '東': '东',
    '廣': '广', '寧': '宁', '陝': '陕', '遼': '辽', '蘇': '苏',
    '貴': '贵', '雲': '云', '慶': '庆', '灣': '湾', '閩': '闽',
    '贛': '赣', '滬': '沪', '漢': '汉', '濟': '济', '魯': '鲁',
    '晉': '晋', '肅': '肃', '瓊': '琼', '粵': '粤', '黔': '黔',
    '滇': '滇',
})

CN_DIGITS = '零一二三四五六七八九'
CN_NUM_RE = re.compile(r'[零一二三四五六七八九十]{1,3}')

# 这些词只说明频道类型，不能单独证明两个名字相关
ALIAS_GENERIC_CORES = {
    '综合', '新闻', '频道', '台', '卫视', '国际', '生活', '购物', '影视',
    '电影', '电视剧', '体育', '财经', '少儿', '卡通', '纪录', '科教',
    '纪实', '公共', '都市', '经济', '娱乐', '音乐', '戏曲', '农业', '法治',
    '社会', '旅游', '英语', '游戏', '测试', '高清', '日韩', '亚洲',
    '现场', '赛事', '剧场', '优选', '精选', '4k', '8k', '套',
}

def _cn_num_to_arabic(text):
    """把「二台」「十套」「十八」等频道编号转成数字，便于比对"""
    def repl(m):
        s = m.group(0)
        if '十' not in s:
            return ''.join(str(CN_DIGITS.index(ch)) for ch in s)
        tens, ones = s.split('十', 1)
        tens_val = CN_DIGITS.index(tens) if tens else 1
        ones_val = CN_DIGITS.index(ones) if ones else 0
        return str(tens_val * 10 + ones_val)
    return CN_NUM_RE.sub(repl, text)

def _alias_core(text):
    """别名比对用的归一化名称：去质量后缀、统一繁简/大小写/编号/常见异名"""
    s = _base_name(text).translate(TRAD_TO_SIMP_CHARS).lower()
    s = re.sub(r'\([^)]*\)|（[^）]*）', '', s)
    s = re.sub(r'(中央电视台|中央台|央视|中央)', 'cctv', s)
    s = s.replace('中国环球电视网', 'cgtn')
    s = s.replace('吉视', '吉林').replace('记录', '纪录').replace('西语', '西班牙语')
    s = re.sub(r'documentary', '纪录', s, flags=re.I)
    s = re.sub(r'spanish|español', '西班牙语', s, flags=re.I)
    s = _cn_num_to_arabic(s)
    s = re.sub(r'电视台|频道|卫视|台|套', '', s)
    s = re.sub(r'新闻|生活|学习|社会|英语|英文', '', s)
    # CCTV-10 的常用台名「科教频道」
    s = re.sub(r'^cctv科教$', 'cctv10', s)
    return re.sub(r'[^\w\u4e00-\u9fff]', '', s)

def _strip_location_prefix(core):
    for loc in _LOCATION_TOKENS:
        if core.startswith(loc) and len(core) > len(loc):
            return core[len(loc):]
    return core

def is_related_alias(name, alias):
    """主名与别名归一化后互为子串，或地名前缀后剩余部分仍是主名的有效片段"""
    main_core = _alias_core(name)
    alias_core = _alias_core(alias)
    if not main_core or not alias_core:
        return False
    if len(alias_core) < 2 or alias_core in ALIAS_GENERIC_CORES:
        return False
    # 频道编号明显不同时不能算同一个频道（东森购物1台 / 2台）
    main_nums = re.findall(r'\d+', main_core)
    alias_nums = re.findall(r'\d+', alias_core)
    if main_nums and alias_nums and main_nums != alias_nums:
        return False
    if main_core in alias_core or alias_core in main_core:
        return True
    stripped = _strip_location_prefix(alias_core)
    return (
        stripped != alias_core
        and len(stripped) >= 2
        and stripped not in ALIAS_GENERIC_CORES
        and stripped in main_core
    )

def related_aliases(name, aliases=None):
    """返回与主名相关的别名；页面展示仍使用完整 aliases，不在这里裁剪"""
    return [alias for alias in aliases or [] if alias and is_related_alias(name, alias)]

def classify_channel_multi(name, aliases=None):
    """返回 (主分类, 分类列表)。主名与别名都参与判断，可命中多个分类。

    4K/8K/超高清 是附加分类：CCTV4K -> 央视 + 4K超高清，
    CCTV8K -> 央视 + 4K超高清；纯 4K 频道（如 4K电视剧）仍以 4K超高清 为主分类。
    典型场景：主名「山东卫视」的别名里有「山东卫视4K」，
    结果同时属于「卫视」和「4K超高清」，主分类仍是「卫视」。
    """
    primary = classify_channel(name)
    found = {primary}
    # 4K/8K 标记可以出现在主名或相关别名中，作为叠加分类
    if _has_uhd(name):
        found.add('4K超高清')
    # 省份购物频道保留省份归属，同时叠加付费分类（如 南方购物 -> 广东 + 付费）
    if primary in PROVINCES and re.search(r'购物|購物', _base_name(name)):
        found.add('付费')
    # 只接受与主名相关的别名，避免污染别名影响分类（如 XINYANG1、三立綜合）
    for alias in related_aliases(name, aliases):
        alias_norm = _norm_alias(alias)
        cat = classify_channel(alias_norm)
        if cat != '其他':
            found.add(cat)
        if _has_uhd(alias):
            found.add('4K超高清')
    # 主分类已经明确时，不再把「其他」当成一个额外分类
    if len(found) > 1:
        found.discard('其他')
    ordered = [c for c in CATEGORY_ORDER if c in found]
    if primary == '其他' and ordered and ordered[0] != '其他':
        primary = ordered[0]
    # 原归属放第一位，4K/8K 作为附加分类跟在后面
    if primary in ordered:
        ordered.remove(primary)
        ordered.insert(0, primary)
    return primary, ordered

def get_sort_key(name):
    category = classify_channel_multi(name, [])[0]
    cat_idx = CATEGORY_ORDER.index(category) if category in CATEGORY_ORDER else len(CATEGORY_ORDER)
    sub_key = name
    # 兼容 CCTV-1 综合 与紧凑命名 CCTV1/CCTV11/CCTV5+；末尾不能紧跟字母/数字，
    # 避免把 CCTV4K / CCTV164K 之类误当成数字频道（它们归入普通央视子序）。
    m = re.match(r'^CCTV-?(\d+)(\+)?(?![\dA-Za-z])', name)
    if m:
        sub_num = int(m.group(1))
        if m.group(2):
            sub_num += 0.5
        sub_key = (0, sub_num, name)
    elif re.match(r'^CGTN', name):
        sub_key = (1, name)
    elif category == '央视':
        sub_key = (2, name)
    else:
        sub_key = (99, name)
    return (cat_idx, sub_key)

def _load_stats():
    try:
        with open(STATS_FILE, encoding='utf-8') as f:
            return json.load(f)
    except Exception:
        return None

def _fmt_date(d):
    return f"{d[:4]}-{d[4:6]}-{d[6:8]}" if len(d) == 8 else ''

def _decode_entity_text(programme):
    """上游存在双重编码实体：源文件里是 &amp;#x27; 之类，XML 解析解掉一层后
    文本仍是字面 &#x27;，最终页面会显示出实体而非标点。

    这里对 title/sub-title/desc 做一次且仅一次 html.unescape：
    - &amp;#x27; -> 解析为 &#x27; -> unescape 为 '
    - 正常文本（不含实体）不受影响，unescape 是无操作
    在写 epg.xml 前完成，epg.xml 与下游 JSON 共用同一份已解码数据，不会二次解码。
    """
    fixed = 0
    for tag in ('title', 'sub-title', 'desc'):
        el = programme.find(tag)
        if el is not None and el.text and '&' in el.text:
            new = html.unescape(el.text)
            if new != el.text:
                el.text = new
                fixed += 1
    return fixed

def _parse_sec(t):
    """解析 YYYYMMDDHHMM[SS]，返回秒级时间戳；空/非法时间返回 None。

    按秒解析，23:59:00-23:59:59 这类 59 秒填充节目是有效区间，
    00:00:00-00:00:01 这类 1 秒边界节目也有效，不能因为分钟差为 0 就丢弃。
    """
    if not t:
        return None
    t = str(t).split()[0]
    if len(t) < 12 or not t[:12].isdigit():
        return None
    sec = int(t[12:14]) if len(t) >= 14 and t[12:14].isdigit() else 0
    try:
        dt = datetime(int(t[:4]), int(t[4:6]), int(t[6:8]),
                      int(t[8:10]), int(t[10:12]), sec)
    except ValueError:
        return None
    return ((dt.toordinal() * 24 + dt.hour) * 60 + dt.minute) * 60 + dt.second

def _write_stats(channel_count, programme_count, days_count, data_start, data_end, data_end_time='', warnings=None,
                 source_max_date='', source_collected_at='', source_files=None):
    stats = {
        'channels': channel_count,
        'programmes': programme_count,
        'days': days_count,
        'data_start': _fmt_date(data_start),
        'data_end': _fmt_date(data_end),
        'data_end_time': data_end_time,
        # 源数据（days/*.xml）的最大日期、最近一次内容变化的时间和内容指纹。
        # 代码 push 触发的重算内容不变，不会刷新这几个字段，看门狗据此区分漏采与重新生成。
        'source_max_date': _fmt_date(source_max_date),
        'source_collected_at': source_collected_at,
        'source_files': source_files or {},
        # 基线下降等异常降级为警告，随统计文件下发，不再中止发布
        'warnings': warnings or [],
        'updated_at': datetime.now(CN_TZ).isoformat(timespec='seconds'),
    }
    with open(STATS_FILE, 'w', encoding='utf-8') as f:
        json.dump(stats, f, ensure_ascii=False, indent=2)
        f.write('\n')

def merge_epg():
    if not os.path.exists(DAYS_DIR):
        print(f"{DAYS_DIR}/ 目录不存在，跳过合并")
        return False

    now_cn = datetime.now(CN_TZ)
    today = now_cn.strftime('%Y%m%d')
    cutoff = (now_cn - timedelta(days=HISTORY_DAYS)).strftime('%Y%m%d')

    day_files = sorted(glob.glob(os.path.join(DAYS_DIR, 'epg_*.xml')))

    if not day_files:
        print(f"{DAYS_DIR}/ 目录下没有EPG文件，跳过合并")
        return False

    warnings = []

    # 今日文件缺失只做警告：是否"真的没有数据"交给看门狗判断，避免采集端晚点时卡死整条管线
    today_file = os.path.join(DAYS_DIR, f'epg_{today}.xml')
    if not os.path.exists(today_file):
        msg = f"缺少今日文件 {today_file}"
        print(msg, file=sys.stderr)
        warnings.append(msg)

    removed_files = []
    for f in day_files[:]:
        basename = os.path.basename(f)
        date_str = basename.replace('epg_', '').replace('.xml', '')
        if len(date_str) == 8 and date_str < cutoff:
            os.remove(f)
            removed_files.append(basename)
            day_files.remove(f)

    if removed_files:
        print(f"清理了 {len(removed_files)} 个过期日期文件: {', '.join(removed_files)}")

    if not day_files:
        print("清理后没有剩余日期文件，中止合并", file=sys.stderr)
        return False

    # 校验日期连续性：中间缺一天时，总量可能仍高于 60%，不能静默发布
    date_set = {
        os.path.basename(f)[4:12]
        for f in day_files
        if len(os.path.basename(f)) >= 12 and os.path.basename(f)[4:12].isdigit()
    }
    if date_set:
        cur = datetime.strptime(min(date_set), '%Y%m%d')
        end = datetime.strptime(max(date_set), '%Y%m%d')
        while cur <= end:
            ds = cur.strftime('%Y%m%d')
            if ds not in date_set and ds != today:
                msg = f"缺少中间日期文件 epg_{ds}.xml"
                print(msg, file=sys.stderr)
                warnings.append(msg)
            cur += timedelta(days=1)

    all_channels = {}
    all_programmes = []
    alias_added = 0
    entity_fixed = 0
    # 源数据指纹：days/*.xml 的「日期 -> 内容 sha256」，用于判断本批源数据是否真的变化
    source_files = {}

    for f in day_files:
        try:
            with open(f, 'rb') as fh:
                raw = fh.read()
            root = ET.fromstring(raw)
            for channel in root.findall('channel'):
                ch_id = channel.get('id', '')
                if not ch_id:
                    continue
                if ch_id not in all_channels:
                    all_channels[ch_id] = copy.deepcopy(channel)
                    continue
                existing = all_channels[ch_id]
                existing_names = {
                    dn.text for dn in existing.findall('display-name') if dn.text
                }
                for dn in channel.findall('display-name'):
                    if dn.text and dn.text not in existing_names:
                        existing.append(copy.deepcopy(dn))
                        existing_names.add(dn.text)
                        alias_added += 1
            for programme in root.findall('programme'):
                entity_fixed += _decode_entity_text(programme)
                all_programmes.append(programme)
        except Exception as e:
            # 半个文件 / 编码损坏都会走到这里；静默跳过会发布缺数据的结果，必须让任务失败
            print(f"解析 {f} 失败: {e}", file=sys.stderr)
            return False
        day_key = os.path.basename(f)[4:12]
        if day_key.isdigit():
            source_files[day_key] = hashlib.sha256(raw).hexdigest()

    if alias_added:
        print(f"别名并集补充了 {alias_added} 个 display-name")
    if entity_fixed:
        print(f"解码了 {entity_fixed} 处双重编码实体")

    prev_stats = _load_stats()
    # 只有 days/*.xml 内容真的有变化（新日期或某个日期文件字节变化）才算一次新的采集。
    # 代码 push 触发的重算内容不变，沿用旧的采集时间，避免把陈旧源数据标成新鲜；
    # 已按历史窗口清理掉的旧日期文件不参与比较，防止清理本身被误判成新采集。
    prev_source_files = (prev_stats or {}).get('source_files') or {}
    source_changed = any(prev_source_files.get(day) != digest for day, digest in source_files.items())
    source_max_date = max(source_files) if source_files else ''
    source_collected_at = (prev_stats or {}).get('source_collected_at') or ''
    if source_changed or not source_collected_at:
        source_collected_at = now_cn.isoformat(timespec='seconds')
    print(f"源数据最大日期 {_fmt_date(source_max_date) or '未知'}，最近采集 {source_collected_at}"
          f"{'（本次有更新）' if source_changed else '（源数据未变化）'}")

    orphan_count = 0
    orphan_samples = []
    owned_programmes = []
    for p in all_programmes:
        ch_id = p.get('channel', '')
        if ch_id not in all_channels:
            orphan_count += 1
            if len(orphan_samples) < 5:
                orphan_samples.append(f"{ch_id or '<空>'}:{p.get('start', '')}")
            continue
        owned_programmes.append(p)

    if orphan_count:
        msg = f"丢弃 {orphan_count} 条孤儿节目（频道不在 all_channels，示例 {orphan_samples}）"
        print(msg, file=sys.stderr)
        warnings.append(msg)

    bad_time_count = 0
    bad_time_samples = []
    duplicate_count = 0
    seen_programmes = set()
    valid_programmes = []  # (element, start_sec, stop_sec)

    for p in owned_programmes:
        s = _parse_sec(p.get('start'))
        e = _parse_sec(p.get('stop'))
        if s is None or e is None or e <= s:
            bad_time_count += 1
            if len(bad_time_samples) < 5:
                bad_time_samples.append(f"{p.get('channel', '')}:{p.get('start', '')}-{p.get('stop', '')}")
            continue
        key = (p.get('channel', ''), p.get('start', ''), p.get('stop', ''), p.get('title') or '')
        if key in seen_programmes:
            duplicate_count += 1
            continue
        seen_programmes.add(key)
        valid_programmes.append((p, s, e))

    if bad_time_count:
        msg = f"跳过 {bad_time_count} 条时间字段无效的节目（示例 {bad_time_samples}）"
        print(msg, file=sys.stderr)
        warnings.append(msg)
    if duplicate_count:
        print(f"去除了 {duplicate_count} 条完全重复节目")

    channels_with_programmes = {p.get('channel', '') for p, _, _ in valid_programmes}
    empty_count = 0
    for ch_id in list(all_channels.keys()):
        if ch_id not in channels_with_programmes:
            del all_channels[ch_id]
            empty_count += 1
    if empty_count:
        print(f"移除了 {empty_count} 个空频道")

    ch_programmes = {}
    for item in valid_programmes:
        ch_programmes.setdefault(item[0].get('channel', ''), []).append(item)

    # 区间扫描：按开始时间排序，每个重叠簇只保留覆盖终点最远的一条，保证结果无重叠
    cleaned_programmes = []
    removed_overlap = 0
    for ch_id, items in ch_programmes.items():
        items.sort(key=lambda x: (x[1], -(x[2] - x[1]), x[2], x[0].get('title') or ''))
        current = None
        for p, s, e in items:
            if current is None:
                current = (p, s, e)
                continue
            cur_p, _, cur_e = current
            if s >= cur_e:
                cleaned_programmes.append(cur_p)
                current = (p, s, e)
            else:
                removed_overlap += 1
                if e > cur_e:
                    current = (p, s, e)
        if current is not None:
            cleaned_programmes.append(current[0])

    if removed_overlap:
        print(f"清理了 {removed_overlap} 个重叠节目")

    def get_channel_sort_key(ch):
        display_names = ch.findall('display-name')
        name = display_names[0].text if display_names else ''
        return get_sort_key(name)

    # 硬拦截只有两条：解析失败（上面已返回）与 0 频道
    if not all_channels:
        print("合并结果为空（0 个频道），中止发布", file=sys.stderr)
        return False

    # 与上次相比明显下降只记警告：频道集合本身会随采集源变化，是否真的没数据由看门狗判断
    if prev_stats:
        prev_ch = prev_stats.get('channels') or 0
        prev_pg = prev_stats.get('programmes') or 0
        if prev_ch and len(all_channels) < prev_ch * MIN_RETAIN_RATIO:
            msg = f"频道数较上次明显下降: {prev_ch} -> {len(all_channels)}"
            print(msg, file=sys.stderr)
            warnings.append(msg)
        if prev_pg and len(cleaned_programmes) < prev_pg * MIN_RETAIN_RATIO:
            msg = f"节目数较上次明显下降: {prev_pg} -> {len(cleaned_programmes)}"
            print(msg, file=sys.stderr)
            warnings.append(msg)

    sorted_channels = sorted(all_channels.values(), key=get_channel_sort_key)

    tv = ET.Element('tv')
    tv.set('generator-info-name', 'EPG')
    for channel in sorted_channels:
        tv.append(channel)
    for programme in cleaned_programmes:
        tv.append(programme)

    tree = ET.ElementTree(tv)
    ET.indent(tree, space='  ')
    # 先写临时文件再原子替换，避免进程被中断时留下截断的 epg.xml
    tmp_path = 'epg.xml.tmp'
    tree.write(tmp_path, encoding='utf-8', xml_declaration=True)
    os.replace(tmp_path, 'epg.xml')

    start_dates = [(p.get('start') or '')[:8] for p in cleaned_programmes]
    end_dates = [(p.get('stop') or '')[:8] for p in cleaned_programmes]
    start_dates = [d for d in start_dates if len(d) == 8]
    end_dates = [d for d in end_dates if len(d) == 8]
    data_start = min(start_dates) if start_dates else ''
    data_end = max(end_dates) if end_dates else ''
    end_times = [(p.get('stop') or '')[:14] for p in cleaned_programmes]
    end_times = [t for t in end_times if len(t) == 14]
    data_end_time = max(end_times) if end_times else ''
    _write_stats(len(all_channels), len(cleaned_programmes), len(day_files), data_start, data_end, data_end_time, warnings,
                 source_max_date, source_collected_at, source_files)

    file_size = os.path.getsize('epg.xml')
    print(f"合并完成! {len(day_files)} 个日期文件, {len(all_channels)} 个频道, {len(cleaned_programmes)} 个节目, {file_size / 1024:.1f}KB")

    return True

if __name__ == '__main__':
    success = merge_epg()
    sys.exit(0 if success else 1)
