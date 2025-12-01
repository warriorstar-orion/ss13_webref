from collections import OrderedDict, defaultdict
import base64
from dataclasses import dataclass, field
from io import BytesIO
from pathlib import Path
from typing import NamedTuple

from flask import Flask, request
from flask import render_template, send_file

from PIL import Image

from avulto import DME, DMI, DMM, Dir, Path as p, TypeDecl

app = Flask(__name__)

Entry = NamedTuple(
    "Entry", [("path", str), ("display_name", str), ("description", str)]
)
ImageFile = NamedTuple(
    "ImageFile", [("path", str), ("dmi", DMI), ("image", Image.Image)]
)

ROOT_PATH = Path("D:/ExternalRepos/third_party/Paradise/")
PARADISE = DME.from_file(ROOT_PATH / "paradise.dme")
PATHS = set(PARADISE.typesof("/obj"))

DICTIONARY = dict()
for path in PATHS:
    if path == "/obj":
        continue
    typedecl = PARADISE.types[path]
    DICTIONARY[path] = Entry(
        path=path,
        display_name=typedecl.var_decl("name").const_val,
        description=typedecl.var_decl("desc").const_val,
    )

IMAGE_CACHE = dict()


def get_image_file(path) -> ImageFile:
    if path not in IMAGE_CACHE:
        print(f"get_image_file(path={path})")
        dmi = DMI.from_file(ROOT_PATH / path)
        image = Image.open(ROOT_PATH / path)
        IMAGE_CACHE[path] = ImageFile(path, dmi, image)

    return IMAGE_CACHE[path]


@app.route("/")
def root():
    return render_template("root.html")


@app.route("/search", methods=["POST"])
def search():
    s = request.form["search"]
    rows = []
    for k, v in DICTIONARY.items():
        if len(rows) < 10:
            if (
                s.lower() in str(k).lower()
                or (v.display_name and s.lower() in v.display_name.lower())
                or (v.description and s.lower() in v.description.lower())
            ):
                rows.append(
                    f"<tr><td><a href='/lookup{k}'>{v.display_name}</a></td><td>{v.description}</td><td>{k}</td></tr>"
                )
        else:
            break

    return "\n".join(rows)


@app.route("/lookup/<path:obj>")
def lookup(obj):
    obj = "/" + obj
    tech_data = f"Type: <tt>{obj}</tt>"
    typedecl = PARADISE.types[obj]
    name = typedecl.var_decl("name").const_val
    if not name:
        name = obj

    sections = OrderedDict()

    icon = typedecl.var_decl("icon").const_val
    icon_state = typedecl.var_decl("icon_state").const_val
    if icon and icon_state:
        image_file = get_image_file(icon)
        icon_state = image_file.dmi.state(icon_state)
        image_data = icon_state.data_rgba8(1, Dir.SOUTH)
        image = Image.frombytes("RGBA", size=image_file.dmi.icon_dims, data=image_data)
        buffered = BytesIO()
        image.save(buffered, format="PNG")
        img_str = base64.b64encode(buffered.getvalue())
        image_string = "data:image/png;base64," + img_str.decode("utf-8")
        sections["Appearance"] = f"<img class='zoom_icon' src='{image_string}' />"
        tech_data += f"<br />Icon file: <tt>{icon}</tt>"
        tech_data += f"<br />Icon state: <tt>{icon_state}</tt>"

    if typedecl.var_decl("desc").const_val:
        sections["Description"] = typedecl.var_decl("desc").const_val

    origin_tech = typedecl.var_decl("origin_tech").const_val
    if origin_tech:
        techs = dict([x.split("=") for x in origin_tech.split(";")])
        sections["Research Breakdown"] = "<br />".join(
            [f"{k}: {techs[k]}" for k in sorted(techs)]
        )

    sections["Technical Data"] = tech_data

    return render_template("entry.html", obj=obj, title=name, sections=sections)


MAIN_AREAS = {
    p("/area/station/medical"),
    p("/area/station/engineering"),
    p("/area/station/science"),
    p("/area/station/service"),
    p("/area/station/security"),
    p("/area/station/supply"),
}

IGNORE_MACHINES = {
    p("/obj/machinery/hologram/holopad"),
}


@app.route("/icon/raw/<path:icon_path>/<string:state_name>")
def raw_icon(icon_path, state_name):
    image_file = get_image_file(icon_path)
    icon_state = image_file.dmi.state(state_name)
    image_data = icon_state.data_rgba8(1, Dir.SOUTH)
    image = Image.frombytes("RGBA", size=image_file.dmi.icon_dims, data=image_data)
    buffered = BytesIO()
    image.save(buffered, format="PNG")
    buffered.seek(0)
    return send_file(
        buffered,
        download_name=f"{icon_path.replace('/', '_')}__{state_name}.png",
        mimetype="image/png",
    )


@dataclass
class MapPartData:
    area: p
    machines: dict[p, int]
    stock_parts: dict[p, int]


@dataclass(frozen=True)
class Atom:
    path: p
    name: str
    icon: str
    icon_state: str

    @classmethod
    def from_typedecl(cls, td: TypeDecl) -> "Atom":
        return Atom(
            path=td.path,
            name=td.var_decl("name").const_val.replace("\improper ", ""),
            icon=td.var_decl("icon").const_val,
            icon_state=td.var_decl("icon_state").const_val,
        )


@dataclass(frozen=True)
class Machine:
    circuitboard: p
    machine_path: p
    machine_name: str
    parts: dict[Atom, int] = field(default_factory=dict)


def make_machine_cache():
    result = {}
    for pth in PARADISE.subtypesof("/obj/item/circuitboard"):
        td = PARADISE.types[pth]
        parts = {}
        req_components = td.var_decl("req_components").const_val
        if not req_components:
            continue
        for comp_pth in req_components.keys():
            atom = Atom.from_typedecl(PARADISE.types[comp_pth])
            parts[atom] = req_components[comp_pth]

        board_name = td.var_decl("board_name").const_val
        build_path = td.var_decl("build_path").const_val

        result[build_path] = Machine(
            circuitboard=pth,
            machine_path=build_path,
            machine_name=board_name,
            parts=parts,
        )

    return result


MACHINE_CACHE: dict[p, Machine] = make_machine_cache()


@app.route("/maps/<string:map>/parts")
def map_parts(map):
    map_path = ROOT_PATH / "_maps" / "map_files" / "stations" / f"{map}.dmm"
    dmm = DMM.from_file(map_path)

    map_parts: dict[p, MapPartData] = {}
    for main_area in MAIN_AREAS:
        map_parts[main_area] = MapPartData(
            area=main_area, machines=defaultdict(int), stock_parts=defaultdict(int)
        )

    for coord in dmm.coords():
        tile = dmm.tiledef(*coord)
        for obj in tile.find("/obj"):
            if tile.prefab_path(obj) in IGNORE_MACHINES:
                continue
            if tile.prefab_path(obj) in MACHINE_CACHE:
                machine = MACHINE_CACHE[tile.prefab_path(obj)]
                for main_area in MAIN_AREAS:
                    if tile.area_path.child_of(main_area):
                        atom = Atom.from_typedecl(PARADISE.types[tile.prefab_path(obj)])
                        map_parts[main_area].machines[atom] += 1
                        for pth, qty in machine.parts.items():
                            map_parts[main_area].stock_parts[pth] += qty

    return render_template("map_parts.html", map_parts=map_parts)
