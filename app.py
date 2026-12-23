"""高雄 YouBike 空站觀察：115-1 地理資訊系統運用程式的 App 範本。

執行方式：在終端機輸入 solara run app.py
"""

from functools import partial
from html import escape
from pathlib import Path
import sqlite3

import pandas as pd
import plotly.graph_objects as go
import solara
from ipyleaflet import DivIcon, LayerGroup, Map, Marker, Popup, TileLayer
from ipywidgets import HTML

import history
from tdx import 取得即時資料, 即時模式, 快取分鐘

縣市 = "Kaohsiung"
所有行政區 = "所有行政區"
未配對行政區 = "行政區未配對"
資料夾 = Path(__file__).parent / "data"
行政區檔案 = 資料夾 / "w9_kaohsiung.gpkg"
if not 行政區檔案.is_file():
    行政區檔案 = 資料夾 / "w9_kaohsiung_terrain.gpkg"


def 讀取行政區():
    """以唯讀方式取得站點代碼和行政區。"""
    if not 行政區檔案.is_file():
        return pd.DataFrame(columns=["StationUID", "行政區"])

    with sqlite3.connect(行政區檔案.as_uri() + "?mode=ro&immutable=1", uri=True) as 連線:
        對照 = pd.read_sql_query(
            'SELECT StationUID, 鄉鎮市區 AS 行政區 FROM stations', 連線
        )
    對照["行政區"] = 對照["行政區"].str.strip().replace("", pd.NA)
    return 對照.dropna().drop_duplicates()


行政區對照 = 讀取行政區()
已知行政區 = sorted(行政區對照["行政區"].unique())

檢查秒數 = 60
站況樣式 = {
    "空車": ("空站", "#D55E00", "polygon(50% 0, 100% 50%, 50% 100%, 0 50%)"),
    "滿站": ("滿車", "#0072B2", "inset(0)"),
    "正常": ("正常", "#009E73", "circle(50%)"),
    "暫停營運": ("暫停營運", "#505050", "polygon(50% 0, 100% 100%, 0 100%)"),
}
標記大小 = 16


def 站況符號(顏色, 形狀):
    """地圖和圖例共用同一個等尺寸符號。"""
    return (
        f'<span aria-hidden="true" style="display:inline-block;vertical-align:middle;'
        f'width:{標記大小}px;height:{標記大小}px;background:#202020;clip-path:{形狀}">'
        f'<span style="display:block;width:100%;height:100%;background:{顏色};'
        f'clip-path:{形狀};transform:scale(.78)"></span></span>'
    )

# 快照只在啟動時讀取。即時模式由開啟的頁面讀取共用快取。
快照 = None if 即時模式 else 取得即時資料(縣市)
歷史座標 = 取得即時資料(縣市, 使用快照=True)["表"][["StationUID", "緯度", "經度"]]
歷史概況 = history.資料概況()
歷史行政區 = [所有行政區, *sorted(history.鄉鎮清單())]
歷史時段 = [f"{小時:02d}:00" for 小時 in history.鄉鎮小時(None)["小時"]]
分級標籤 = ["0%", "大於 0% 至 25%", "大於 25% 至 50%", "大於 50% 至 75%", "大於 75%"]
空車色階 = ["#eff3ff", "#bdd7e7", "#6baed6", "#3182bd", "#08519c"]
滿站色階 = ["#fff5eb", "#fdd0a2", "#fdae6b", "#e6550d", "#a63603"]


def use_定時檢查():
    """頁面開啟時檢查共用快取，離開頁面時取消等待。"""
    初始資料 = solara.use_memo(lambda: 取得即時資料(縣市) if 即時模式 else 快照, [])

    def 檢查(取消):
        if 即時模式:
            while not 取消.wait(檢查秒數):
                yield 取得即時資料(縣市)

    結果 = solara.use_thread(檢查, [], intrusive_cancel=False)
    return 結果.value or 初始資料


def 建立底圖(有座標):
    """依站點分布設定地圖範圍，並留出邊界。"""
    中心點 = (有座標["緯度"].mean(), 有座標["經度"].mean())
    底圖 = TileLayer(
        name="臺灣通用電子地圖",
        url="https://wmts.nlsc.gov.tw/wmts/EMAP/default/GoogleMapsCompatible/{z}/{y}/{x}",
        attribution="© 內政部國土測繪中心",
        max_zoom=20,
    )
    地圖 = Map(center=中心點, zoom=11, layers=(底圖,))
    地圖.layout.height = "480px"
    地圖.layout.width = "100%"
    緯度留白 = max((有座標["緯度"].max() - 有座標["緯度"].min()) * 0.08, 0.003)
    經度留白 = max((有座標["經度"].max() - 有座標["經度"].min()) * 0.08, 0.003)
    地圖.fit_bounds(
        [
            [有座標["緯度"].min() - 緯度留白, 有座標["經度"].min() - 經度留白],
            [有座標["緯度"].max() + 緯度留白, 有座標["經度"].max() + 經度留白],
        ]
    )
    return 地圖


def 建立站點地圖(資料):
    """每種站況共用一個地圖圖層，站點可點選查看資訊。"""
    有座標 = 資料.dropna(subset=["緯度", "經度"])
    if 有座標.empty:
        return None

    地圖 = 建立底圖(有座標)
    站點資訊 = HTML()
    彈出視窗 = Popup(child=站點資訊, close_button=True, auto_close=True)

    def 顯示站點(站, 標籤, **事件):
        可借車 = 站["可借車"]
        可還空位 = 站["可還空位"]
        借車文字 = f"{可借車} 台" if pd.notna(可借車) else "無資料"
        還車文字 = f"{可還空位} 位" if pd.notna(可還空位) else "無資料"
        站點資訊.value = (
            f"<strong>{escape(站['站名'])}</strong><br>"
            f"{標籤}<br>可借車 {借車文字}<br>可還空位 {還車文字}"
        )
        彈出視窗.location = (站["緯度"], 站["經度"])
        if 彈出視窗 in 地圖.layers:
            地圖.remove(彈出視窗)
        地圖.add(彈出視窗)

    for 狀態, (標籤, 顏色, 形狀) in 站況樣式.items():
        圖示 = DivIcon(
            html=f'<span class="station-marker-symbol">{站況符號(顏色, 形狀)}</span>',
            icon_size=(標記大小, 標記大小),
            icon_anchor=(標記大小 // 2, 標記大小 // 2),
        )
        站點 = 有座標[有座標["狀態"] == 狀態]
        標記們 = []
        for 站 in 站點.to_dict("records"):
            標記 = Marker(
                location=(站["緯度"], 站["經度"]),
                title=f"{站['站名']}（{標籤}）",
                icon=圖示,
                draggable=False,
            )
            標記.on_click(partial(顯示站點, 站, 標籤))
            標記們.append(標記)
        地圖.add(LayerGroup(name=標籤, layers=標記們))

    return 地圖

# 門檻變更時，頁面會重新計算空站比例。
門檻 = solara.reactive(0)


def 計算站況(營運資料, 門檻值, 分組):
    """彙總營運站的空站與滿站數，兩種比例都以營運站為分母。"""
    計數資料 = 營運資料.assign(
        空站=營運資料["可借車"].le(門檻值).fillna(False),
        滿站=營運資料["可還空位"].eq(0).fillna(False),
    )
    統計 = 計數資料.groupby(分組).agg(
        營運站數=("StationUID", "size"),
        空站數=("空站", "sum"),
        滿站數=("滿站", "sum"),
    )
    統計["空站比例"] = 統計["空站數"] / 統計["營運站數"]
    統計["滿站比例"] = 統計["滿站數"] / 統計["營運站數"]
    return 統計


def 顯示行政區表格(統計, 選取區):
    """將站數與比例放在同一列，凸顯目前選取的行政區。"""
    欄位 = ["營運站數", "空站數", "空站比例", "滿站數", "滿站比例"]
    表頭 = "".join(f'<th scope="col">{名稱}</th>' for 名稱 in ["行政區", *欄位])
    資料列 = []
    for 行政區, 數值 in 統計.iterrows():
        已選取 = 行政區 == 選取區
        標籤 = escape(行政區) + ("（已選取）" if 已選取 else "")
        樣式 = ' class="selected-district"' if 已選取 else ""
        儲存格 = []
        for 名稱 in 欄位:
            值 = 數值[名稱]
            if 名稱.endswith("比例"):
                文字 = f"{值:.1%}" if pd.notna(值) else "—"
            else:
                文字 = f"{值:,.0f}"
            儲存格.append(
                f'<td><span class="mobile-metric" aria-hidden="true">{名稱}</span>{文字}</td>'
            )
        資料列.append(f'<tr{樣式}><th scope="row">{標籤}</th>{"".join(儲存格)}</tr>')

    solara.Style("""
        .district-summary table { width: 100%; border-collapse: collapse; white-space: nowrap; }
        .district-summary th, .district-summary td { padding: 8px 12px; border-bottom: 1px solid #8885; }
        .district-summary th[scope="row"] { text-align: left; font-weight: normal; }
        .district-summary td { text-align: right; }
        .district-summary .selected-district { background: #0072b220; }
        .district-summary .selected-district th { font-weight: bold; }
        .district-summary .mobile-metric { display: none; }

        @media (max-width: 600px) {
            .district-summary table { display: block; white-space: normal; }
            .district-summary thead {
                position: absolute;
                width: 1px;
                height: 1px;
                overflow: hidden;
                clip-path: inset(50%);
            }
            .district-summary tbody { display: block; }
            .district-summary tr {
                display: grid;
                grid-template-columns: repeat(2, minmax(0, 1fr));
                padding: 8px 0;
                border-bottom: 1px solid #8885;
            }
            .district-summary th[scope="row"] { grid-column: 1 / -1; font-weight: bold; }
            .district-summary th, .district-summary td {
                border: 0;
                text-align: left;
                overflow-wrap: anywhere;
            }
            .district-summary .mobile-metric { display: block; font-size: 0.85em; }
        }
    """)
    solara.HTML(
        tag="div",
        classes=["district-summary"],
        style="width: 100%; min-width: 0;",
        unsafe_innerHTML=(
            f'<table aria-label="各行政區站況"><thead><tr>{表頭}</tr></thead>'
            f'<tbody>{"".join(資料列)}</tbody></table>'
        ),
    )


def 格式化時間(時間):
    return 時間.strftime("%Y-%m-%d %H:%M:%S") if pd.notna(時間) else "無資料"


@solara.component
def 即時頁():
    資料 = use_定時檢查()
    原始站點 = 資料["表"]
    站點資料 = solara.use_memo(
        lambda: 原始站點.merge(行政區對照, on="StationUID", how="left", validate="many_to_one")
        .fillna({"行政區": 未配對行政區}),
        [id(原始站點)],
    )
    有未配對 = bool(站點資料["行政區"].eq(未配對行政區).any())
    各區 = 已知行政區 + ([未配對行政區] if 有未配對 else [])
    選項 = [所有行政區] + 各區
    選取區, 設定選取區 = solara.use_state(所有行政區)
    顯示區 = 選取區 if 選取區 in 選項 else 所有行政區

    def 取得顯示站點():
        if 顯示區 == 所有行政區:
            return 站點資料
        return 站點資料[站點資料["行政區"] == 顯示區]

    顯示站點 = solara.use_memo(取得顯示站點, [id(站點資料), 顯示區])
    地圖 = solara.use_memo(lambda: 建立站點地圖(顯示站點), [id(顯示站點)])
    營運資料 = 站點資料[站點資料["ServiceStatus"] == 1]
    顯示營運站 = 顯示站點[顯示站點["ServiceStatus"] == 1]
    站數 = len(顯示營運站)
    空車站數 = int(顯示營運站["可借車"].eq(0).sum())
    滿站數 = int(顯示營運站["可還空位"].eq(0).sum())
    空車比例 = f"{空車站數 / 站數:.1%}" if 站數 else "無營運站"
    滿站比例 = f"{滿站數 / 站數:.1%}" if 站數 else "無營運站"

    with solara.Column(style={"width": "100%", "min-width": "0"}):
        solara.Title("高雄Youbike站點即時空站與滿站資訊")
        solara.Link("/history", children=["歷史"])
        solara.Markdown("# 高雄Youbike站點即時空站與滿站資訊")
        來源 = "TDX 高雄 YouBike 快照" if 資料["抓取時間"] is None else "TDX 高雄 YouBike 即時資料"
        solara.Markdown(
            f"資料來源為 **{來源}**。  \n"
            f"借還車資料時間為 **{格式化時間(資料['資料時間'])}**（臺灣時間）。"
        )
        if 即時模式:
            solara.Markdown(
                f"下次可更新時間為 **{格式化時間(資料['下次更新'])}**（臺灣時間）。  \n"
                f"借還車資料通常每 **{快取分鐘} 分鐘**更新一次。"
                f"頁面開啟時每 **{檢查秒數} 秒**檢查一次共用快取。"
            )
        else:
            solara.Markdown("下次更新時間與更新頻率皆不適用，目前顯示固定快照。")
        if 資料["錯誤"]:
            solara.Warning(f"{資料['錯誤']}。目前顯示先前取得的資料。")

        if 行政區對照.empty:
            solara.Warning("找不到站點行政區對照，目前仍可查看全市站點。")
        else:
            solara.Markdown(f"行政區來源為 `{行政區檔案.name}`，以 StationUID 配對。")
        solara.Select("行政區", value=顯示區, values=選項, on_value=設定選取區)

        solara.Markdown(f"## {顯示區}站點地圖")
        solara.Style("""
            .leaflet-div-icon:has(.station-marker-symbol) {
                background: transparent;
                border: 0;
            }
            .station-marker-symbol { display: flex; }
        """)
        圖例項目 = [
            f'<span style="white-space:nowrap">{站況符號(顏色, 形狀)} {標籤}</span>'
            for 標籤, 顏色, 形狀 in 站況樣式.values()
        ]
        solara.HTML(
            style="display:flex;flex-wrap:wrap;gap:8px 16px;",
            unsafe_innerHTML="".join(圖例項目),
        )
        if 地圖 is None:
            solara.Markdown("目前沒有可用座標的站點。")
        else:
            solara.display(地圖)

        with solara.ColumnsResponsive(default=12, small=[6, 6]):
            with solara.Card("空車站數"):
                solara.Markdown(f"## {空車站數:,} 站")
            with solara.Card("空車比例"):
                solara.Markdown(f"## {空車比例}")
            with solara.Card("滿站數"):
                solara.Markdown(f"## {滿站數:,} 站")
            with solara.Card("滿站比例"):
                solara.Markdown(f"## {滿站比例}")
        solara.Markdown(
            f"分母為目前範圍的營運站數（{站數:,} 站）。空車比例以可借車 0 台的營運站為分子，"
            "滿站比例以可還空位 0 位的營運站為分子。"
        )

        solara.Markdown("## 各行政區站況比較")
        solara.SliderInt("空站門檻（可借車數上限）", value=門檻, min=0, max=5)
        solara.Markdown(f"表格中的空站為可借車 ≤ {門檻.value} 台的營運站。")
        各區統計 = 計算站況(營運資料, 門檻.value, "行政區").reindex(各區)
        站數欄 = ["營運站數", "空站數", "滿站數"]
        各區統計[站數欄] = 各區統計[站數欄].fillna(0).astype(int)
        顯示行政區表格(各區統計, 顯示區)


def 小時空車圖(統計):
    """顯示站次比例，並在各時段標出使用的快照數。"""
    時段 = [f"{小時:02d}:00" for 小時 in 統計["小時"]]
    圖 = go.Figure(go.Bar(
        x=時段,
        y=統計["空車比例"],
        customdata=統計[["快照數", "空車站次", "站次"]],
        text=[f"{比例:.1%}（{數量} 次）" for 比例, 數量 in zip(統計["空車比例"], 統計["快照數"])],
        textposition="auto",
        marker_color=["#a63603" if 數量 <= 2 else "#0072B2" for 數量 in 統計["快照數"]],
        hovertemplate=(
            "%{x}｜空車比例 %{y:.1%}<br>快照 %{customdata[0]} 次"
            "<br>空車 %{customdata[1]} ／營運 %{customdata[2]} 站次<extra></extra>"
        ),
    ))
    圖.update_layout(
        height=310,
        margin=dict(l=48, r=16, t=20, b=48),
        xaxis=dict(title="臺灣時間", type="category"),
        yaxis=dict(title="空車比例", tickformat=".0%", rangemode="tozero"),
    )
    return 圖


def 比例分級(比例):
    """將比例換成圖例中的五級索引。"""
    return sum(比例 > 門檻值 for 門檻值 in (0, .25, .50, .75))


def 建立歷史地圖(站點, 顯示空車, 顯示滿站, 選取行政區):
    """外圈顯示空車比例，中心顯示滿站比例。"""
    有座標 = 站點.dropna(subset=["緯度", "經度"])
    if 有座標.empty:
        return None

    地圖 = 建立底圖(有座標)
    圖示們 = {}
    標記們 = []
    for 站 in 有座標.to_dict("records"):
        空車級 = 比例分級(站["空車比例"]) if 顯示空車 else None
        滿站級 = 比例分級(站["滿站比例"]) if 顯示滿站 else None
        分級 = (空車級, 滿站級)
        if 分級 not in 圖示們:
            外圈 = 空車色階[空車級] if 顯示空車 else "#ececec"
            中心 = 滿站色階[滿站級] if 顯示滿站 else ("#ffffff" if 顯示空車 else "#666666")
            圖示們[分級] = DivIcon(
                html=(
                    '<span class="station-marker-symbol" aria-hidden="true" '
                    'style="display:flex;width:18px;height:18px;border-radius:50%;'
                    f'border:1px solid #222;background:{外圈};align-items:center;justify-content:center">'
                    f'<span style="width:8px;height:8px;border:1px solid #333;border-radius:50%;background:{中心}"></span>'
                    '</span>'
                ),
                icon_size=(18, 18),
                icon_anchor=(9, 9),
            )
        標記 = Marker(
            location=(站["緯度"], 站["經度"]),
            title=(
                f"{站['站名']}（{站['鄉鎮市區']}）｜營運 {站['營運次數']} 次"
                f"｜空車 {站['空車比例']:.1%}｜滿站 {站['滿站比例']:.1%}"
            ),
            icon=圖示們[分級],
            draggable=False,
        )
        標記.on_click(lambda 行政區=站["鄉鎮市區"], **事件: 選取行政區(行政區))
        標記們.append(標記)
    地圖.add(LayerGroup(name="歷史站點", layers=標記們))
    return 地圖


def 顯示分級圖例(名稱, 色階):
    圖例 = "".join(
        f'<span style="white-space:nowrap"><span aria-hidden="true" '
        f'style="display:inline-block;width:12px;height:12px;border:1px solid #333;background:{顏色}">'
        f'</span> {標籤}</span>'
        for 顏色, 標籤 in zip(色階, 分級標籤)
    )
    solara.HTML(style="display:flex;flex-wrap:wrap;gap:4px 12px;", unsafe_innerHTML=f"<strong>{名稱}</strong>{圖例}")


@solara.component
def 歷史頁():
    選取區, 設定選取區 = solara.use_state(所有行政區)
    時段, 設定時段 = solara.use_state(歷史時段[0] if 歷史時段 else None)
    顯示空車, 設定顯示空車 = solara.use_state(False)
    顯示滿站, 設定顯示滿站 = solara.use_state(False)
    鄉鎮 = None if 選取區 == 所有行政區 else 選取區
    小時統計 = solara.use_memo(lambda: history.鄉鎮小時(鄉鎮), [鄉鎮])

    def 取得地圖站點():
        if 時段 is None:
            return None
        站點 = history.站點小時(鄉鎮, int(時段[:2]))
        return 站點.merge(歷史座標, on="StationUID", how="left", validate="many_to_one")

    地圖站點 = solara.use_memo(取得地圖站點, [鄉鎮, 時段])
    地圖 = solara.use_memo(
        lambda: 建立歷史地圖(地圖站點, 顯示空車, 顯示滿站, 設定選取區) if 地圖站點 is not None else None,
        [id(地圖站點), 顯示空車, 顯示滿站],
    )

    with solara.Column(style={"width": "100%", "min-width": "0"}):
        solara.Title("高雄 YouBike 歷史資料")
        solara.Link("/", children=["回即時頁"])
        solara.Markdown("# 高雄 YouBike 歷史資料")
        solara.Info("本頁只負責查詢歷史資料，並不是即時資料，也不會自動更新。")
        開始 = 格式化時間(歷史概況["開始"])
        結束 = 格式化時間(歷史概況["結束"])
        solara.Markdown(
            f"資料來源為 TDX 高雄 YouBike 歷史快照。行政區採用 HW13 站點對照表，"
            "座標來自儲存在專案中的 TDX 站點快照。  \n"
            f"資料時間為 **{開始} 至 {結束}**（臺灣時間），共 **{歷史概況['快照數']} 次快照**。  \n"
            "歷史資料隨專案一起部署。新增快照後須重新部署，頁面才會顯示新資料。"
        )
        solara.Select("行政區", value=選取區, values=歷史行政區, on_value=設定選取區)
        solara.Markdown(f"## {選取區}各小時空車比例")
        if 小時統計.empty:
            solara.Info("目前沒有可統計的歷史資料。")
        else:
            solara.FigurePlotly(小時空車圖(小時統計))
            少量時段 = 小時統計[小時統計["快照數"] <= 2]
            if not 少量時段.empty:
                時段說明 = "、".join(
                    f"{列.小時:02d}:00（{列.快照數} 次）" for 列 in 少量時段.itertuples()
                )
                solara.Warning(f"{時段說明}的快照較少，空車比例可能無法代表整個小時。")
            solara.Markdown("空車比例以可借車為 0 的站次除以正常營運的總站次。")

        if not 歷史時段:
            return
        solara.Markdown("## 歷史站點地圖")
        solara.Select("地圖時段（臺灣時間）", value=時段, values=歷史時段, on_value=設定時段)
        with solara.Row():
            solara.Checkbox(label="空車比例", value=顯示空車, on_value=設定顯示空車)
            solara.Checkbox(label="滿站比例", value=顯示滿站, on_value=設定顯示滿站)
        solara.Markdown(
            "點選站點可切換到該行政區。分級以每站在所選時段的營運次數為分母，"
            "空車指可借車 0 台，滿站指可還空位 0 位。"
        )
        if 顯示空車:
            顯示分級圖例("空車比例（外圈）", 空車色階)
        if 顯示滿站:
            顯示分級圖例("滿站比例（中心）", 滿站色階)
        if 地圖 is None:
            solara.Info("這個行政區和時段沒有可定位的營運站點。")
        else:
            缺座標數 = int(地圖站點[["緯度", "經度"]].isna().any(axis=1).sum())
            if 缺座標數:
                solara.Info(f"有 {缺座標數} 個歷史站點未配對到座標。")
            solara.Style("""
                .leaflet-div-icon:has(.station-marker-symbol) {
                    background: transparent;
                    border: 0;
                }
            """)
            solara.display(地圖)


routes = [
    solara.Route(path="/", component=即時頁, label="即時"),
    solara.Route(path="history", component=歷史頁, label="歷史"),
]
