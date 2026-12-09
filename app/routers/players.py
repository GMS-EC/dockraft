from typing import Optional
from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.core.activity_manager import activity_manager
from app.core.instance_context import get_current_user_ctx
from app.core.security import get_current_user
from app.core.player_manager import player_manager

router = APIRouter(tags=["players"])


def _log_player_action(action: str, details: str, status: str = "info") -> None:
    try:
        u = get_current_user_ctx() or {}
        activity_manager.log(
            category="players",
            action=action,
            details=details,
            user=str(u.get("username") or "admin"),
            status=status,
        )
    except Exception:
        pass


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
    res = await player_manager.kick_player(req.player, req.reason or "")
    if isinstance(res, dict) and res.get("status") == "success":
        reason_s = f" (Motivo: {req.reason})" if req.reason else ""
        _log_player_action("Jugador expulsado", f"Expulsado {req.player}{reason_s}", "warning")
    return res


@router.post("/api/players/kick-all", dependencies=[Depends(get_current_user)])
async def kick_all_players(req: KickAllRequest = KickAllRequest()):
    res = await player_manager.kick_all_players(req.reason or "Mantenimiento del servidor")
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("Expulsión masiva", f"Motivo: {req.reason or 'Mantenimiento del servidor'}", "warning")
    return res


@router.post("/api/players/ban", dependencies=[Depends(get_current_user)])
async def ban_player(req: PlayerActionRequest):
    res = await player_manager.ban_player(req.player, req.reason or "")
    if isinstance(res, dict) and res.get("status") == "success":
        reason_s = f" (Motivo: {req.reason})" if req.reason else ""
        _log_player_action("Jugador baneado", f"Baneado {req.player}{reason_s}", "warning")
    return res


@router.post("/api/players/pardon", dependencies=[Depends(get_current_user)])
async def pardon_player(req: PlayerActionRequest):
    res = await player_manager.pardon_player(req.player)
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("Jugador desbaneado", f"Desbaneado {req.player}", "success")
    return res


@router.post("/api/players/op", dependencies=[Depends(get_current_user)])
async def op_player(req: PlayerActionRequest):
    res = await player_manager.set_op(req.player, True)
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("OP otorgado", f"Otorgado OP a {req.player}", "warning")
    return res


@router.post("/api/players/deop", dependencies=[Depends(get_current_user)])
async def deop_player(req: PlayerActionRequest):
    res = await player_manager.set_op(req.player, False)
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("OP revocado", f"Revocado OP a {req.player}", "info")
    return res


@router.post("/api/players/add", dependencies=[Depends(get_current_user)])
async def add_player(req: PlayerActionRequest):
    res = player_manager.add_player(req.player)
    if req.whitelist and isinstance(res, dict) and res.get("status") == "success":
        wl_res = await player_manager.set_whitelist_player(req.player, True)
        if isinstance(wl_res, dict) and wl_res.get("status") == "success":
            res["whitelisted"] = True
            res["message"] = f"{res['message']} También añadido a la whitelist."
            _log_player_action("Whitelist añadida", f"Añadido {req.player} a la whitelist", "success")
        elif isinstance(wl_res, dict) and wl_res.get("status") == "error":
            return wl_res
    return res


@router.post("/api/players/whitelist/toggle", dependencies=[Depends(get_current_user)])
async def toggle_whitelist(req: WhitelistToggleRequest):
    res = await player_manager.set_whitelist_enabled(req.enabled)
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("Whitelist actualizada", "Whitelist activada" if req.enabled else "Whitelist desactivada", "info")
    return res


@router.post("/api/players/whitelist/add", dependencies=[Depends(get_current_user)])
async def whitelist_add_player(req: PlayerActionRequest):
    res = await player_manager.set_whitelist_player(req.player, True)
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("Whitelist añadida", f"Añadido {req.player} a la whitelist", "success")
    return res


@router.post("/api/players/whitelist/remove", dependencies=[Depends(get_current_user)])
async def whitelist_remove_player(req: PlayerActionRequest):
    res = await player_manager.set_whitelist_player(req.player, False)
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("Whitelist quitada", f"Quitado {req.player} de la whitelist", "info")
    return res


@router.post("/api/players/whitelist/add-all", dependencies=[Depends(get_current_user)])
async def whitelist_add_all_players(req: WhitelistAllRequest = WhitelistAllRequest()):
    res = await player_manager.whitelist_all_players(only_online=req.only_online)
    if isinstance(res, dict) and res.get("status") == "success":
        _log_player_action("Whitelist masiva", str(res.get("message") or "Jugadores añadidos a la whitelist"), "success")
    return res

