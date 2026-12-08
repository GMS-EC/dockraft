from typing import Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.security import get_current_user
from app.core.player_manager import player_manager

router = APIRouter(tags=["players"])


class PlayerActionRequest(BaseModel):
    player: str
    reason: Optional[str] = ""
    whitelist: bool = False


class KickAllRequest(BaseModel):
    reason: Optional[str] = "Mantenimiento del servidor"


class WhitelistToggleRequest(BaseModel):
    enabled: bool


class WhitelistAllRequest(BaseModel):
    only_online: bool = False


@router.get("/api/players/list", dependencies=[Depends(get_current_user)])
async def get_players_list():
    """Returns unified player directory, active connections, and ban list."""
    return player_manager.get_all_data()


@router.post("/api/players/kick", dependencies=[Depends(get_current_user)])
async def kick_player(req: PlayerActionRequest):
    return await player_manager.kick_player(req.player, req.reason or "")


@router.post("/api/players/kick-all", dependencies=[Depends(get_current_user)])
async def kick_all_players(req: KickAllRequest = KickAllRequest()):
    return await player_manager.kick_all_players(req.reason or "Mantenimiento del servidor")


@router.post("/api/players/ban", dependencies=[Depends(get_current_user)])
async def ban_player(req: PlayerActionRequest):
    return await player_manager.ban_player(req.player, req.reason or "")


@router.post("/api/players/pardon", dependencies=[Depends(get_current_user)])
async def pardon_player(req: PlayerActionRequest):
    return await player_manager.pardon_player(req.player)


@router.post("/api/players/op", dependencies=[Depends(get_current_user)])
async def op_player(req: PlayerActionRequest):
    return await player_manager.set_op(req.player, True)


@router.post("/api/players/deop", dependencies=[Depends(get_current_user)])
async def deop_player(req: PlayerActionRequest):
    return await player_manager.set_op(req.player, False)


@router.post("/api/players/add", dependencies=[Depends(get_current_user)])
async def add_player(req: PlayerActionRequest):
    res = player_manager.add_player(req.player)
    if req.whitelist and isinstance(res, dict) and res.get("status") == "success":
        wl_res = await player_manager.set_whitelist_player(req.player, True)
        if isinstance(wl_res, dict) and wl_res.get("status") == "success":
            res["whitelisted"] = True
            res["message"] = f"{res['message']} También añadido a la whitelist."
        elif isinstance(wl_res, dict) and wl_res.get("status") == "error":
            return wl_res
    return res


@router.post("/api/players/whitelist/toggle", dependencies=[Depends(get_current_user)])
async def toggle_whitelist(req: WhitelistToggleRequest):
    return await player_manager.set_whitelist_enabled(req.enabled)


@router.post("/api/players/whitelist/add", dependencies=[Depends(get_current_user)])
async def whitelist_add_player(req: PlayerActionRequest):
    return await player_manager.set_whitelist_player(req.player, True)


@router.post("/api/players/whitelist/remove", dependencies=[Depends(get_current_user)])
async def whitelist_remove_player(req: PlayerActionRequest):
    return await player_manager.set_whitelist_player(req.player, False)


@router.post("/api/players/whitelist/add-all", dependencies=[Depends(get_current_user)])
async def whitelist_add_all_players(req: WhitelistAllRequest = WhitelistAllRequest()):
    return await player_manager.whitelist_all_players(only_online=req.only_online)

