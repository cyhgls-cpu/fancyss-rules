# fancyss-rules

从规则维护项目的源地址定时拉取最新内容，在本仓库完成清洗、合并、去重和编译。**不镜像 hq450/fancyss 的成品 DAT 或 rules_ng2 明文规则。**

## 版本与更新地址

| 插件版本 | 更新目录 | 清单 |
|---|---|---|
| fancyss 3.3.9–3.6.0 | `rules_ng/` | `rules.json.js` |
| fancyss 3.6.1+ | `rules_ng2/` | `meta/rule_counts.json` |

3.6.1 的 `ss_rule_update.sh` 中设置：

```sh
URL_MAIN="https://raw.githubusercontent.com/cyhgls-cpu/fancyss-rules/main/rules_ng2"
```

旧版仍使用 `.../main/rules_ng`。新版清单包含 `date`、`generated_at`、DAT 的 MD5/字节数、各分类数量、国内 IPv4 地址总数和分流预设计数。`meta/assets.json` 列出来源，`meta/build.json` 记录此次直接下载内容的 SHA256；规则数量由本地实际编译内容计算。

## 核心规则沿用原来源

| 分类 | 直接下载源 |
|---|---|
| GFW | [Loyalsoldier gfw.txt](https://raw.githubusercontent.com/Loyalsoldier/v2ray-rules-dat/release/gfw.txt)、[gfwlist](https://raw.githubusercontent.com/gfwlist/gfwlist/master/gfwlist.txt)、[blackmatrix7 Proxy.list](https://raw.githubusercontent.com/blackmatrix7/ios_rule_script/master/rule/Clash/Proxy/Proxy.list) 合并 |
| 国内域名 | [dnsmasq-china-list accelerated-domains.china.conf](https://raw.githubusercontent.com/felixonmars/dnsmasq-china-list/master/accelerated-domains.china.conf) |
| 国内 IPv4 | [misakaio chnroutes](https://raw.githubusercontent.com/misakaio/chnroutes2/master/chnroutes.txt) + [APNIC](https://ftp.apnic.net/apnic/stats/apnic/delegated-apnic-latest) |
| 国内 IPv6 | APNIC 中国 IPv6 分配 |
| Apple/Google 中国域名、DNS 测试 | dnsmasq-china-list 的 `apple.china.conf`、`google.china.conf`、`cdn-testlist.txt` |
| 广告 | [anti-ad](https://anti-ad.net/domains.txt)，保留旧版 `adslist.gz`；3.6.1 当前内置更新契约没有独立 adslist 分类，未将广告混入 `block-list` |

白名单、黑名单、block-list、rotlist、udplist 仍为仓库内静态维护文件。`block-list` 与广告过滤不是同一个分类。

## 新增 AI、流媒体等分类的直接来源

完整、可修改的地址见 [config/assets.json](config/assets.json)，分流预设组合见 [config/presets.json](config/presets.json)。这两份定义参考 fancyss 3.6.1 的分类契约；构建时直接请求下面的项目，不从 fancyss 下载已生成的数据。

| 分类 | 来源 |
|---|---|
| AI 总合集 | DustinWin `ai.list` + 666OS OpenAI + v2fly Anthropic/Google DeepMind + MetaCubeX Apple Intelligence、xAI、Perplexity、Cursor、GitHub Copilot |
| OpenAI | [666OS/rules](https://github.com/666OS/rules/tree/geo/site) `openai.txt` |
| Claude / Gemini | [v2fly/domain-list-community](https://github.com/v2fly/domain-list-community/tree/master/data) `anthropic` / `google-deepmind` |
| YouTube、Netflix、Disney、Max、Prime Video、Apple TV、Spotify、TikTok、Bilibili、Media | [DustinWin/domain-list-custom](https://github.com/DustinWin/domain-list-custom/tree/domains) 对应 `.list` |
| 巴哈姆特、学术、PayPal、国内游戏/微软 | [MetaCubeX/meta-rules-dat](https://github.com/MetaCubeX/meta-rules-dat/tree/meta/geo/geosite) 对应 `.list` |
| Telegram、Twitter、GitHub、Google、Apple、Microsoft、社交媒体等域名 | 666OS `geo/site/` |
| Netflix、Telegram、Twitter、Cloudflare、private IP | 666OS `geo/ip/` |
| Discord 域名 | v2fly `data/discord` |
| PUBG 海外服 | `config/site/pubg.txt` 由仓库手工维护。初始清单取自 fancyss 3.6.8 hnd full 的 PUBG 分类，含 14 条域名后缀和 1 条精确匹配。每日构建重新编译，域名变更需更新此文件。 |
| Discord IP | `config/ip/discord.txt` 本地维护；没有伪装成实时下载源。初始种子来源记录在 assets.json |

这些都是社区维护的匹配列表，不是各服务商发布的权威域名/IP 声明。转换保留 `domain`（后缀）、`full`（精确）、`keyword` 的区别；与 fancyss 的源清洗策略一致，远端正则不纳入本构建。DLC 的属性标签移除；未解析的 include 会报错，避免静默漏规则。

国内 IP 在新版中按 IPv4/IPv6 分别合并重叠网段，覆盖集合不变，避免重复统计地址。旧版文本与按行计数方式保留。

## 自动更新与本地构建

GitHub Actions 保留原计划：每天 UTC 16:10（北京时间次日 00:10），也可在 Actions 页面手动运行。这里的更新是每次运行直接拉取最新源，不是持续推送；GitHub 的定时调度可能延迟。

```sh
bash scripts/build_rules.sh rules_ng
python3 scripts/build_rules_ng2.py
python3 -m pip install -r requirements-test.txt
python3 -m unittest discover -s tests -v
```

旧版构建依赖 Bash、curl、gzip、base64、md5sum、awk、sed、Python 3，jq 可选。新版生成器只用 Python 标准库，protobuf 仅用于独立解码测试。

流程：拉取原源 → 清洗旧版规则 → 拉取新增分类源 → 编译 DAT → 生成清单 → 独立 protobuf 解码验证 → 同一个 Git 提交发布新旧目录。必需源下载失败、计数不足、分类数量大幅下降或校验失败时工作流失败，不提交半套数据。GFW 的补充源/APNIC 的 IPv4 补充仍按原脚本作为可选源；主源及 IPv6 源必须成功。

`rules_ng2/site`、`ip` 是可审阅文本；`dat` 为插件读取的文件。离线复现可使用：

```sh
python3 scripts/build_rules_ng2.py --source-root rules_ng2 --output /tmp/rules-ng2-rebuild
```

该参数只读取指定的本地 seed，不访问 hq450。在线直接下载地址及内容哈希在已发布的 assets/build 元数据中可追溯。
