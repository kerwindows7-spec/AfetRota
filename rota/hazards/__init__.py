"""Risk data: places and roads to be careful with in a fire, earthquake or flood.

    cells.py    areas on a fine grid
    osm.py      download of woods, waterways and building ages (OpenStreetMap)
    terrain.py  download and reading of ground height
    build.py    turns the downloads into risk areas
    data.py     saving, loading, importing official GeoJSON data
    index.py    which roads of a network are affected

Everything here is a screening aid based on open data. It is not an official hazard
map, and "no mark" never means "safe".
"""
