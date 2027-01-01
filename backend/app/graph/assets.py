"""Tell imports of styles, pictures and the like from imports of code.

A bundler lets TypeScript import them. They are no part of the code
graph, so nothing is lost if such an import is not followed.
"""

from collections.abc import Collection, Iterable

from app.graph.edges import NotFollowed

_CODE = frozenset({"ts", "tsx", "js", "jsx", "mts", "cts", "mjs", "cjs"})

# Any other ending may be a part of a code file's name: ``./user.service``
# is user.service.ts.
_ASSETS = frozenset(
    (
        # Styles
        "css scss sass less styl stylus pcss postcss "
        # Pictures
        "svg png jpg jpeg gif webp avif apng ico bmp tif tiff heic "
        # Fonts
        "woff woff2 ttf otf eot "
        # Sound and films
        "mp3 wav ogg oga m4a aac flac opus mp4 webm ogv mov m4v vtt "
        # Data and text
        "json json5 jsonc yaml yml toml xml csv tsv txt md mdx html htm "
        "pdf sql graphql gql proto "
        # Programs for elsewhere, and models
        "wasm glsl vert frag wgsl gltf glb hdr onnx zip "
        # Code that no reader here knows
        "vue svelte astro"
    ).split(),
)


def without_assets(
    not_followed: Iterable[NotFollowed],
    paths: Collection[str],
) -> list[NotFollowed]:
    """Leave out the imports of files that are no code.

    An ending of code files in ``paths`` counts as code: beside
    ``theme.css.ts``, ``"./button.css"`` may be such a file too.
    """

    found = [(item, _ending(item)) for item in not_followed]

    if not any(ending in _ASSETS for _, ending in found):
        return [item for item, _ in found]

    names = (path.rpartition("/")[2].lower().split(".") for path in paths)
    code = {
        parts[-2] for parts in names if len(parts) > 2 and parts[-1] in _CODE
    }

    return [item for item, ending in found if ending not in _ASSETS - code]


def _ending(
    item: NotFollowed,
) -> str:
    """``svg`` of ``"./logo.svg?react"``; empty if it has none."""

    if not item.what.startswith('"'):
        # ``import app.json`` in Python means a module.
        return ""

    module = item.what.strip('"').partition("?")[0]
    name = module.rpartition("/")[2]

    return name.rpartition(".")[2].lower() if "." in name else ""
