import base64
import configparser
import html
from pathlib import Path

import geopandas as gpd
import folium
import streamlit as st
import streamlit.components.v1 as components
import xyzservices.providers as xyz
from PIL import Image
from streamlit_folium import st_folium

TITLE = "Schöne Orte, Hotels, Hütten, Wanderungen, etc. - Mimas Reisegedächtnis"
st.set_page_config(page_title=TITLE, layout="wide")
st.title(TITLE)

BASE = Path(__file__).parent  # Dateilinks in grafik/dokument sind relativ zu diesem Ordner

# Anzeige der Attribute aus anzeige.ini: 0 = nicht, 1 = Pop-up, 2 = Bereich rechts
ini = configparser.ConfigParser()
ini.optionxform = str  # Groß-/Kleinschreibung der Attributnamen erhalten
ini.read(BASE / "anzeige.ini", encoding="utf-8")
anzeige = {k: v.strip() for k, v in ini["anzeige"].items()} if ini.has_section("anzeige") else {}
POPUP_FIELDS = [k for k, v in anzeige.items() if v == "1"]
RIGHT_FIELDS = [k for k, v in anzeige.items() if v == "2"]


def as_links(v) -> list:
    """weblink darf ein einzelner Link oder eine Liste von Links sein."""
    if v is None:
        return []
    items = [v] if isinstance(v, str) else list(v)
    return [str(x).strip() for x in items if str(x).strip()]


def has_value(f, v) -> bool:
    return bool(as_links(v)) if f == "weblink" else v not in (None, "")


def popup_value(f, v) -> str:
    if f == "weblink":
        return "<br>".join(f"<a href='{html.escape(u)}' target='_blank'>{html.escape(u)}</a>"
                           for u in as_links(v))
    return html.escape(str(v))


def popup_html(props) -> str:
    rows = "".join(
        f"<tr><th style='text-align:left;padding-right:8px;vertical-align:top'>{f}</th>"
        f"<td>{popup_value(f, props[f])}</td></tr>"
        for f in POPUP_FIELDS if has_value(f, props.get(f))
    )
    return f"<table>{rows}</table>"


# Daten laden (relativ zum Skript), nach WGS84 umrechnen
gdf = gpd.read_file(BASE / "locations.geojson").to_crs(4326).fillna("")
gdf["fid"] = range(len(gdf))  # interne Kennung, um das angeklickte Feature wiederzufinden

# Hintergrundkarten (umschaltbar über die Ebenen-Steuerung); die erste ist Standard
keys = configparser.ConfigParser()
keys.read(BASE / "api_keys.ini", encoding="utf-8")
tf_key = keys.get("keys", "thunderforest", fallback="").strip()
if not tf_key:  # z. B. Streamlit Community Cloud: Schlüssel unter "Secrets" als thunderforest = "..."
    try:
        tf_key = str(st.secrets.get("thunderforest", "")).strip()
    except Exception:  # keine secrets.toml vorhanden
        tf_key = ""

m = folium.Map(tiles=None)
folium.TileLayer("OpenStreetMap", name="OpenStreetMap").add_to(m)
folium.TileLayer(xyz.OpenTopoMap, name="OpenTopoMap", show=False).add_to(m)
folium.TileLayer(xyz.Esri.WorldImagery, name="Esri Satellit", show=False).add_to(m)
folium.TileLayer(xyz.Esri.WorldGrayCanvas, name="Esri Hellgrau", show=False).add_to(m)
folium.TileLayer(xyz.SwissFederalGeoportal.NationalMapColor, name="swisstopo Landeskarte", show=False).add_to(m)
if tf_key:
    folium.TileLayer(xyz.Thunderforest.Outdoors(apikey=tf_key), name="Thunderforest Outdoors",
                     show=False).add_to(m)
minx, miny, maxx, maxy = gdf.total_bounds
m.fit_bounds([[miny, minx], [maxy, maxx]])

fg_points = folium.FeatureGroup(name="Punkte").add_to(m)
fg_geoms = folium.FeatureGroup(name="Flächen und Linien (als Raute)").add_to(m)

# Symbolfarbe nach Attribut "status"; leerer oder unbekannter Status = grau
STATUS_COLORS = {"schon besucht": "#2e7d32", "muss ich noch hin": "#d32f2f"}
DEFAULT_COLOR = "#9e9e9e"


def status_color(props) -> str:
    return STATUS_COLORS.get(str(props.get("status", "")).strip(), DEFAULT_COLOR)


def diamond(color: str) -> folium.Marker:
    html_ = (f'<div style="width:12px;height:12px;background:{color};opacity:0.85;'
             f'border:1px solid #333;transform:rotate(45deg)"></div>')
    return folium.Marker(icon=folium.DivIcon(html=html_, icon_size=(14, 14), icon_anchor=(7, 7)))


# Ein GeoJson-Layer je Feature, damit jedes Popup eigenes HTML haben kann.
# Flächen und Linien erscheinen zunächst nur als Raute (representative_point liegt sicher im Polygon).
for i in range(len(gdf)):
    row = gdf.iloc[[i]].copy()
    props = row.iloc[0]
    is_point = props.geometry.geom_type == "Point"
    if not is_point:
        row["geometry"] = row.representative_point()
    color = status_color(props)
    folium.GeoJson(
        row,
        marker=folium.CircleMarker(radius=6, color=color, fill=True, fill_color=color, fill_opacity=0.8)
        if is_point else diamond(color),
        tooltip=f"{props['name']} ({props['kategorie']})",
        popup=folium.Popup(popup_html(props), max_width=300) if POPUP_FIELDS else None,
    ).add_to(fg_points if is_point else fg_geoms)

folium.LayerControl().add_to(m)

# Echte Geometrie des zuletzt angeklickten Features (Wert aus dem vorigen Durchlauf).
# feature_group_to_add blendet sie ein, ohne die Karte neu aufzubauen (Zoom/Ausschnitt bleiben).
sel = (st.session_state.get("karte") or {}).get("last_active_drawing")
fg_sel = folium.FeatureGroup(name="Auswahl")
if sel and "fid" in sel["properties"]:
    sel_row = gdf.iloc[[sel["properties"]["fid"]]]
    if sel_row.iloc[0].geometry.geom_type != "Point":
        c = status_color(sel_row.iloc[0])
        folium.GeoJson(
            sel_row,
            style_function=lambda f: {"fillColor": c, "color": c, "weight": 3, "fillOpacity": 0.3},
        ).add_to(fg_sel)

col_map, col_info = st.columns([3, 2])
with col_map:
    out = st_folium(m, key="karte", height=450, use_container_width=True,
                    feature_group_to_add=fg_sel, returned_objects=["last_active_drawing"])

with col_info:
    feat = out.get("last_active_drawing") if out else None
    if not feat:
        st.info("Auf einen Punkt oder eine Raute klicken.")
    else:
        props = feat["properties"]
        st.subheader(props["name"])

        for f in RIGHT_FIELDS:
            if has_value(f, props.get(f)):
                if f == "weblink":
                    val = "  \n".join(f"[{u}]({u})" for u in as_links(props[f]))
                else:
                    val = props[f]
                st.markdown(f"**{f}:** {val}")

        img = props.get("grafik", "")
        if img and (BASE / img).is_file():
            # Foto eingebettet (base64); Symbol ⛶ öffnet es per Blob-URL in einem neuen Tab
            path = BASE / img
            with Image.open(path) as im:
                w, h = im.size
            mime = "image/png" if path.suffix.lower() == ".png" else "image/jpeg"
            b64 = base64.b64encode(path.read_bytes()).decode()
            components.html(
                f"""<div style="position:relative;width:100%;max-width:400px;margin:0">
<img id="f" src="data:{mime};base64,{b64}" style="width:100%;display:block">
<a id="v" target="_blank" title="In neuem Tab öffnen" style="position:absolute;top:6px;right:6px;
 background:rgba(255,255,255,.85);border-radius:4px;padding:0 6px;font:20px sans-serif;
 text-decoration:none;color:#333">⛶</a>
</div>
<script>
const bin = atob("{b64}"), bytes = new Uint8Array(bin.length);
for (let i = 0; i < bin.length; i++) bytes[i] = bin.charCodeAt(i);
document.getElementById("v").href = URL.createObjectURL(new Blob([bytes], {{type: "{mime}"}}));
</script>""",
                height=round(400 * h / w) + 10,
            )
        elif img:
            st.warning(f"Grafik nicht gefunden: {img}")

        doc = props.get("dokument", "")
        if doc and (BASE / doc).is_file():
            path = BASE / doc
            st.download_button("Dokument herunterladen", data=path.read_bytes(),
                               file_name=path.name, mime="application/pdf")
            st.pdf(str(path), height=560)
        elif doc:
            st.warning(f"Dokument nicht gefunden: {doc}")
        else:
            st.caption("Kein Dokument zugeordnet.")
