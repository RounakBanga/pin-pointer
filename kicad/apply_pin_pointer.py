#!/usr/bin/env python3
"""Apply the Pin-Pointer integration to a KiCad source tree.

Idempotent: every edit is guarded by a marker, so running it twice is a no-op.
New files come from kicad/kicad-src and kicad/engine; existing KiCad files are
edited with exact-anchor insertions, and the script fails loudly if an anchor
is missing (KiCad moved), instead of guessing.

Usage: apply_pin_pointer.py /path/to/kicad
"""
import shutil
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NEW_FILES = {
    "eeschema/widgets/panel_pin_pointer.h": HERE / "kicad-src/eeschema/widgets/panel_pin_pointer.h",
    "eeschema/widgets/panel_pin_pointer.cpp": HERE / "kicad-src/eeschema/widgets/panel_pin_pointer.cpp",
    "eeschema/pin_pointer/pin_pointer_controller.h": HERE / "kicad-src/eeschema/pin_pointer/pin_pointer_controller.h",
    "eeschema/pin_pointer/pin_pointer_controller.cpp": HERE / "kicad-src/eeschema/pin_pointer/pin_pointer_controller.cpp",
    "eeschema/pin_pointer/pin_pointer_query.h": HERE / "kicad-src/eeschema/pin_pointer/pin_pointer_query.h",
    "eeschema/pin_pointer/pin_pointer_query.cpp": HERE / "kicad-src/eeschema/pin_pointer/pin_pointer_query.cpp",
    "eeschema/pin_pointer/pin_pointer_placer.h": HERE / "kicad-src/eeschema/pin_pointer/pin_pointer_placer.h",
    "eeschema/pin_pointer/pin_pointer_placer.cpp": HERE / "kicad-src/eeschema/pin_pointer/pin_pointer_placer.cpp",
}
ENGINE_FILES = [p for p in sorted((HERE / "engine").glob("pp_*")) if p.suffix in (".h", ".cpp")]
ENGINE_FILES.append(HERE / "engine/CMakeLists.txt")

RESOURCE_FILES = sorted(p for p in (HERE / "kicad-src/resources").rglob("*") if p.is_file())

changed = []


def edit(root, rel, marker, anchor, new, where="after", count=1):
    """Insert `new` before/after `anchor` in rel unless `marker` is already present."""
    path = root / rel
    text = path.read_text()
    if marker in text:
        return
    if text.count(anchor) < 1:
        sys.exit(f"ANCHOR NOT FOUND in {rel}: {anchor[:70]!r}")
    idx = text.index(anchor)
    if where == "after":
        idx += len(anchor)
    text = text[:idx] + new + text[idx:]
    path.write_text(text)
    changed.append(rel)


def copy(root, rel, src):
    dst = root / rel
    dst.parent.mkdir(parents=True, exist_ok=True)
    if not dst.exists() or dst.read_bytes() != src.read_bytes():
        shutil.copyfile(src, dst)
        changed.append(rel)


def main(root):
    for rel, src in NEW_FILES.items():
        copy(root, rel, src)
    for src in ENGINE_FILES:
        copy(root, f"eeschema/pin_pointer/engine/{src.name}", src)
    for src in RESOURCE_FILES:                     # the toolbar/menu icon: SVG sources and rendered PNGs
        copy(root, "resources/" + str(src.relative_to(HERE / "kicad-src/resources")), src)

    # ---- icon registration (the PNGs are rendered with inkscape + pngcrush, see kicad/README.md) ----
    edit(root, "resources/bitmaps_png/CMakeLists.txt", "    pin_pointer\n",
         "    autoplace_fields\n", "    pin_pointer\n", count=1)
    edit(root, "include/bitmaps/bitmaps_list.h", "    pin_pointer,",
         "    autoplace_fields,\n", "    pin_pointer,\n")
    path = root / "common/bitmap_info.cpp"
    text = path.read_text()
    if "BITMAPS::pin_pointer" not in text:
        out = []
        for line in text.splitlines(keepends=True):
            out.append(line)
            if "BITMAPS::autoplace_fields]" in line:
                out.append(line.replace("autoplace_fields", "pin_pointer"))
        path.write_text("".join(out))
        changed.append("common/bitmap_info.cpp")

    # ---- settings --------------------------------------------------------------------------
    edit(root, "eeschema/eeschema_settings.h", "pin_pointer_show",
         "        int  remote_symbol_panel_float_height;\n",
         "        bool pin_pointer_show;\n        int  pin_pointer_panel_docked_width;\n")
    edit(root, "eeschema/eeschema_settings.h", "PIN_POINTER_SETTINGS",
         "    struct AUTOPLACE_FIELDS\n",
         "    struct PIN_POINTER_SETTINGS\n    {\n"
         "        bool enabled;    ///< Pin-Pointer suggestions are active (the switch in the panel)\n"
         "    };\n\n", where="before")
    edit(root, "eeschema/eeschema_settings.h", "m_PinPointer",
         "    REMOTE_PROVIDER_SETTINGS  m_RemoteSymbol;\n",
         "    PIN_POINTER_SETTINGS      m_PinPointer;\n")
    edit(root, "eeschema/eeschema_settings.h", "defaultPinPointerPaneInfo",
         "extern const wxAuiPaneInfo& defaultRemoteSymbolPaneInfo( wxWindow* aWindow );\n",
         "extern const wxAuiPaneInfo& defaultPinPointerPaneInfo( wxWindow* aWindow );\n")

    edit(root, "eeschema/eeschema_settings.cpp", "defaultPinPointerPaneInfo",
         "EESCHEMA_SETTINGS::EESCHEMA_SETTINGS() :\n",
         '''const wxAuiPaneInfo& defaultPinPointerPaneInfo( wxWindow* aWindow )
{
    static wxAuiPaneInfo paneInfo;

    paneInfo.Name( PinPointerPaneName() )
            .Caption( _( "Pin-Pointer" ) )
            .CaptionVisible( true )
            .PaneBorder( true )
            .Right().Layer( 3 ).Position( 4 )
            .TopDockable( false )
            .BottomDockable( false )
            .CloseButton( true )
            .MinSize( aWindow->FromDIP( wxSize( 240, 120 ) ) )
            .BestSize( aWindow->FromDIP( wxSize( 300, 320 ) ) )
            .FloatingSize( aWindow->FromDIP( wxSize( 340, 480 ) ) )
            .FloatingPosition( aWindow->FromDIP( wxPoint( 80, 240 ) ) )
            .Show( false );

    return paneInfo;
}


''', where="before")
    edit(root, "eeschema/eeschema_settings.cpp", "widgets/panel_pin_pointer.h",
         "#include <eeschema_settings.h>\n", "#include <widgets/panel_pin_pointer.h>\n")
    edit(root, "eeschema/eeschema_settings.cpp", '"aui.pin_pointer_show"',
         '    m_params.emplace_back( new PARAM<int>( "aui.remote_symbol_panel_float_height",\n'
         '            &m_AuiPanels.remote_symbol_panel_float_height, -1 ) );\n',
         '\n    m_params.emplace_back( new PARAM<bool>( "aui.pin_pointer_show",\n'
         '            &m_AuiPanels.pin_pointer_show, false ) );\n\n'
         '    m_params.emplace_back( new PARAM<int>( "aui.pin_pointer_panel_docked_width",\n'
         '            &m_AuiPanels.pin_pointer_panel_docked_width, -1 ) );\n\n'
         '    m_params.emplace_back( new PARAM<bool>( "pin_pointer.enabled",\n'
         '            &m_PinPointer.enabled, false ) );\n')

    # ---- actions ---------------------------------------------------------------------------
    edit(root, "eeschema/tools/sch_actions.h", "showPinPointerPanel",
         "    static TOOL_ACTION showRemoteSymbolPanel;\n",
         "    static TOOL_ACTION showPinPointerPanel;\n    static TOOL_ACTION togglePinPointer;\n")
    edit(root, "eeschema/tools/sch_actions.cpp", "showPinPointerPanel",
         "TOOL_ACTION SCH_ACTIONS::saveSheetAsDesignBlock( TOOL_ACTION_ARGS()\n",
         '''TOOL_ACTION SCH_ACTIONS::showPinPointerPanel( TOOL_ACTION_ARGS()
        .Name( "eeschema.PinPointer.showPanel" )
        .Scope( AS_GLOBAL )
        .FriendlyName( _( "Pin-Pointer" ) )
        .Tooltip( _( "Show/hide the Pin-Pointer panel" ) )
        .Icon( BITMAPS::pin_pointer ) );

TOOL_ACTION SCH_ACTIONS::togglePinPointer( TOOL_ACTION_ARGS()
        .Name( "eeschema.PinPointer.toggle" )
        .Scope( AS_GLOBAL )
        .DefaultHotkey( MD_CTRL + MD_SHIFT + 'P' )
        .FriendlyName( _( "Pin-Pointer Suggestions" ) )
        .Tooltip( _( "Turn Pin-Pointer pin suggestions on or off" ) )
        .Icon( BITMAPS::pin_pointer )
        .ToolbarState( TOOLBAR_STATE::TOGGLE ) );

''', where="before")

    edit(root, "eeschema/tools/sch_editor_control.h", "TogglePinPointerPanel",
         "    int ToggleRemoteSymbolPanel( const TOOL_EVENT& aEvent );\n",
         "    int TogglePinPointerPanel( const TOOL_EVENT& aEvent );\n"
         "    int TogglePinPointer( const TOOL_EVENT& aEvent );\n")
    edit(root, "eeschema/tools/sch_editor_control.cpp", "TogglePinPointerPanel",
         "int SCH_EDITOR_CONTROL::ToggleRemoteSymbolPanel( const TOOL_EVENT& aEvent )\n",
         '''int SCH_EDITOR_CONTROL::TogglePinPointerPanel( const TOOL_EVENT& aEvent )
{
    getEditFrame<SCH_EDIT_FRAME>()->TogglePinPointerPanel();
    return 0;
}


int SCH_EDITOR_CONTROL::TogglePinPointer( const TOOL_EVENT& aEvent )
{
    getEditFrame<SCH_EDIT_FRAME>()->TogglePinPointer();
    return 0;
}




''', where="before")
    edit(root, "eeschema/tools/sch_editor_control.cpp", "showPinPointerPanel.MakeEvent",
         "    Go( &SCH_EDITOR_CONTROL::ToggleRemoteSymbolPanel, SCH_ACTIONS::showRemoteSymbolPanel.MakeEvent() );\n",
         "    Go( &SCH_EDITOR_CONTROL::TogglePinPointerPanel,   SCH_ACTIONS::showPinPointerPanel.MakeEvent() );\n"
         "    Go( &SCH_EDITOR_CONTROL::TogglePinPointer,        SCH_ACTIONS::togglePinPointer.MakeEvent() );\n")

    # ---- place suggestions: actions with the keys 1 2 3, the handler, Escape --------------------
    edit(root, "eeschema/tools/sch_actions.h", "pinPointerPlace1",
         "    static TOOL_ACTION togglePinPointer;\n",
         "    static TOOL_ACTION pinPointerPlace1;\n    static TOOL_ACTION pinPointerPlace2;\n"
         "    static TOOL_ACTION pinPointerPlace3;\n")
    edit(root, "eeschema/tools/sch_actions.cpp", "pinPointerPlace1",
         "TOOL_ACTION SCH_ACTIONS::saveSheetAsDesignBlock( TOOL_ACTION_ARGS()\n",
         '''TOOL_ACTION SCH_ACTIONS::pinPointerPlace1( TOOL_ACTION_ARGS()
        .Name( "eeschema.PinPointer.place1" )
        .Scope( AS_GLOBAL )
        .DefaultHotkey( '1' )
        .FriendlyName( _( "Place Pin-Pointer Suggestion 1" ) )
        .Tooltip( _( "Place the first suggestion for the pin under the pointer" ) ) );

TOOL_ACTION SCH_ACTIONS::pinPointerPlace2( TOOL_ACTION_ARGS()
        .Name( "eeschema.PinPointer.place2" )
        .Scope( AS_GLOBAL )
        .DefaultHotkey( '2' )
        .FriendlyName( _( "Place Pin-Pointer Suggestion 2" ) )
        .Tooltip( _( "Place the second suggestion for the pin under the pointer" ) ) );

TOOL_ACTION SCH_ACTIONS::pinPointerPlace3( TOOL_ACTION_ARGS()
        .Name( "eeschema.PinPointer.place3" )
        .Scope( AS_GLOBAL )
        .DefaultHotkey( '3' )
        .FriendlyName( _( "Place Pin-Pointer Suggestion 3" ) )
        .Tooltip( _( "Place the third suggestion for the pin under the pointer" ) ) );

''', where="before")
    edit(root, "eeschema/tools/sch_editor_control.h", "PinPointerPlace",
         "    int TogglePinPointer( const TOOL_EVENT& aEvent );\n",
         "    int PinPointerPlace( const TOOL_EVENT& aEvent );\n")
    edit(root, "eeschema/tools/sch_editor_control.cpp", "SCH_EDITOR_CONTROL::PinPointerPlace",
         "int SCH_EDITOR_CONTROL::ToggleRemoteSymbolPanel( const TOOL_EVENT& aEvent )\n",
         '''int SCH_EDITOR_CONTROL::PinPointerPlace( const TOOL_EVENT& aEvent )
{
    PIN_POINTER_CONTROLLER* pinPointer = getEditFrame<SCH_EDIT_FRAME>()->GetPinPointer();

    if( !pinPointer || !pinPointer->IsEnabled() )
        return 0;

    int index = aEvent.IsAction( &SCH_ACTIONS::pinPointerPlace1 ) ? 0
                : aEvent.IsAction( &SCH_ACTIONS::pinPointerPlace2 ) ? 1 : 2;

    pinPointer->AcceptSuggestion( index );
    return 0;
}''' + "\n\n", where="before")
    edit(root, "eeschema/tools/sch_editor_control.cpp", "pinPointerPlace1.MakeEvent",
         "    Go( &SCH_EDITOR_CONTROL::TogglePinPointer,        SCH_ACTIONS::togglePinPointer.MakeEvent() );\n",
         "    Go( &SCH_EDITOR_CONTROL::PinPointerPlace,         SCH_ACTIONS::pinPointerPlace1.MakeEvent() );\n"
         "    Go( &SCH_EDITOR_CONTROL::PinPointerPlace,         SCH_ACTIONS::pinPointerPlace2.MakeEvent() );\n"
         "    Go( &SCH_EDITOR_CONTROL::PinPointerPlace,         SCH_ACTIONS::pinPointerPlace3.MakeEvent() );\n")
    edit(root, "eeschema/tools/sch_selection_tool.cpp", "pinPointer->Dismiss()",
         "        else if( evt->IsCancelInteractive() )\n"
         "        {\n"
         "            m_disambiguateTimer.Stop();\n",
         "\n            // Pin-Pointer: Escape also dismisses its suggestions and ghost.\n"
         "            if( SCH_EDIT_FRAME* ppFrame = dynamic_cast<SCH_EDIT_FRAME*>( m_frame ) )\n"
         "            {\n"
         "                if( PIN_POINTER_CONTROLLER* pinPointer = ppFrame->GetPinPointer() )\n"
         "                    pinPointer->Dismiss();\n"
         "            }\n")

    edit(root, "eeschema/tools/sch_editor_control.cpp", "pin_pointer/pin_pointer_controller.h",
         "#include <symbol_edit_frame.h>\n", "#include <pin_pointer/pin_pointer_controller.h>\n")

    # ---- frame -----------------------------------------------------------------------------
    f = "eeschema/sch_edit_frame.h"
    edit(root, f, "class PANEL_PIN_POINTER;", "class PANEL_REMOTE_SYMBOL;\n",
         "class PANEL_PIN_POINTER;\nclass PIN_POINTER_CONTROLLER;\n")
    edit(root, f, "TogglePinPointerPanel", "    void ToggleRemoteSymbolPanel();\n",
         '''
    /// Show or hide the Pin-Pointer dock panel.
    void TogglePinPointerPanel();

    /// Turn Pin-Pointer suggestions on or off (the switch in the panel).
    void TogglePinPointer();

    /// @return the Pin-Pointer controller (never null after the frame is constructed).
    PIN_POINTER_CONTROLLER* GetPinPointer() const { return m_pinPointer.get(); }
''')
    edit(root, f, "m_pinPointerPane", "    PANEL_REMOTE_SYMBOL*        m_remoteSymbolPane;\n",
         "    PANEL_PIN_POINTER*          m_pinPointerPane;\n"
         "    std::unique_ptr<PIN_POINTER_CONTROLLER> m_pinPointer;\n")

    f = "eeschema/sch_edit_frame.cpp"
    edit(root, f, "m_pinPointer->Invalidate()", "    EDA_BASE_FRAME::OnModify();\n\n    if( GetScreen() )\n    {\n        GetScreen()->SetContentModified();",
         "    if( m_pinPointer )\n        m_pinPointer->Invalidate();\n\n", where="before")
    edit(root, f, "panel_pin_pointer.h", "#include <widgets/panel_remote_symbol.h>\n",
         "#include <widgets/panel_pin_pointer.h>\n#include <pin_pointer/pin_pointer_controller.h>\n")
    edit(root, f, "new PANEL_PIN_POINTER", "    m_remoteSymbolPane = new PANEL_REMOTE_SYMBOL( this );\n",
         "    m_pinPointerPane = new PANEL_PIN_POINTER( this );\n"
         "    m_pinPointer = std::make_unique<PIN_POINTER_CONTROLLER>( this, m_pinPointerPane );\n")
    edit(root, f, "defaultPinPointerPaneInfo( this )",
         "    m_auimgr.AddPane( m_remoteSymbolPane, defaultRemoteSymbolPaneInfo( this ) );\n",
         "    m_auimgr.AddPane( m_pinPointerPane, defaultPinPointerPaneInfo( this ) );\n")
    edit(root, f, "PinPointerPaneName() ).Show(",
         "    updateSelectionFilterVisbility();\n",
         "    m_auimgr.GetPane( PinPointerPaneName() ).Show( aui_cfg.pin_pointer_show );\n\n", where="before")
    edit(root, f, "pin_pointer_panel_docked_width, -1 );",
         "    if( aui_cfg.remote_symbol_show )\n    {\n"
         "        SetAuiPaneSize( m_auimgr, remoteSymbolPane, aui_cfg.remote_symbol_panel_docked_width, -1 );\n    }\n",
         "\n    if( aui_cfg.pin_pointer_show && aui_cfg.pin_pointer_panel_docked_width > 0 )\n"
         "    {\n        SetAuiPaneSize( m_auimgr, m_auimgr.GetPane( PinPointerPaneName() ),\n"
         "                        aui_cfg.pin_pointer_panel_docked_width, -1 );\n    }\n")
    edit(root, f, "pinPointerShownCond",
         "    auto undoCond =\n",
         '''    auto pinPointerShownCond =
            [ this ] (const SELECTION& aSel )
            {
                return m_auimgr.GetPane( PinPointerPaneName() ).IsShown();
            };

    auto pinPointerOnCond =
            [ this ] (const SELECTION& aSel )
            {
                return m_pinPointer && m_pinPointer->IsEnabled();
            };

''', where="before")
    edit(root, f, "SCH_ACTIONS::togglePinPointer,",
         "    mgr->SetConditions( SCH_ACTIONS::showRemoteSymbolPanel, CHECK( remoteSymbolCond ) );\n",
         "    mgr->SetConditions( SCH_ACTIONS::showPinPointerPanel,   CHECK( pinPointerShownCond ) );\n"
         "    mgr->SetConditions( SCH_ACTIONS::togglePinPointer,      CHECK( pinPointerOnCond ) );\n")
    edit(root, f, 'Caption( _( "Pin-Pointer" ) )',
         '    m_auimgr.GetPane( RemoteSymbolPaneName() ).Caption( _( "Remote Symbols" ) );\n',
         '    m_auimgr.GetPane( PinPointerPaneName() ).Caption( _( "Pin-Pointer" ) );\n')
    edit(root, f, "SCH_EDIT_FRAME::TogglePinPointerPanel",
         "void SCH_EDIT_FRAME::SetSchematic( SCHEMATIC* aSchematic )\n",
         '''void SCH_EDIT_FRAME::TogglePinPointerPanel()
{
    EESCHEMA_SETTINGS* cfg = eeconfig();

    wxCHECK( cfg, /* void */ );

    wxAuiPaneInfo& pane = m_auimgr.GetPane( PinPointerPaneName() );

    pane.Show( !pane.IsShown() );

    if( pane.IsShown() )
    {
        if( !pane.IsFloating() && cfg->m_AuiPanels.pin_pointer_panel_docked_width > 0 )
            SetAuiPaneSize( m_auimgr, pane, cfg->m_AuiPanels.pin_pointer_panel_docked_width, -1 );
    }
    else if( !pane.IsFloating() )
    {
        cfg->m_AuiPanels.pin_pointer_panel_docked_width = m_pinPointerPane->GetSize().x;
    }

    m_auimgr.Update();
}


void SCH_EDIT_FRAME::TogglePinPointer()
{
    // Suggestions only make sense with the panel visible; show it when turning them on.
    if( !m_pinPointer->IsEnabled() && !m_auimgr.GetPane( PinPointerPaneName() ).IsShown() )
        TogglePinPointerPanel();

    m_pinPointer->SetEnabled( !m_pinPointer->IsEnabled() );
}


''', where="before")

    # ---- menu / toolbar --------------------------------------------------------------------
    edit(root, "eeschema/menubar.cpp", "showPinPointerPanel",
         "    viewMenu->Add( showHidePanels );\n",
         "    showHidePanels->Add( SCH_ACTIONS::showPinPointerPanel, ACTION_MENU::CHECK );\n\n", where="before")
    path = root / "eeschema/toolbars_sch_editor.cpp"
    t = path.read_text()
    if "togglePinPointer" not in t:
        a = "              .AppendAction( SCH_ACTIONS::showHierarchy )\n              .AppendAction( ACTIONS::showProperties );\n"
        if a not in t:
            sys.exit("ANCHOR NOT FOUND in toolbars_sch_editor.cpp")
        t = t.replace(a, "              .AppendAction( SCH_ACTIONS::showHierarchy )\n"
                         "              .AppendAction( ACTIONS::showProperties )\n"
                         "              .AppendAction( SCH_ACTIONS::togglePinPointer );\n", 1)
        path.write_text(t)
        changed.append("eeschema/toolbars_sch_editor.cpp")

    edit(root, "eeschema/eeschema_config.cpp", "pin_pointer_show",
         "            cfg->m_AuiPanels.remote_symbol_panel_float_width = remoteSymbolPane.floating_size.x;\n        }\n",
         "\n        wxAuiPaneInfo& pinPointerPane = m_auimgr.GetPane( PinPointerPaneName() );\n"
         "        cfg->m_AuiPanels.pin_pointer_show = pinPointerPane.IsShown();\n\n"
         "        if( pinPointerPane.IsDocked() && m_pinPointerPane )\n"
         "            cfg->m_AuiPanels.pin_pointer_panel_docked_width = m_pinPointerPane->GetSize().x;\n")
    edit(root, "eeschema/eeschema_config.cpp", "panel_pin_pointer.h",
         "#include <sch_edit_frame.h>\n", "#include <widgets/panel_pin_pointer.h>\n")

    # ---- hover hook (selection tool motion branch) -----------------------------------------
    sel = "eeschema/tools/sch_selection_tool.cpp"
    edit(root, sel, "pin_pointer/pin_pointer_controller.h",
         "#include <connection_graph.h>\n", "#include <pin_pointer/pin_pointer_controller.h>\n")
    hit = ("            if( CollectHits( collector, evt->Position() ) )\n            {\n"
           "                narrowSelection( collector, evt->Position(), false, false, nullptr );\n\n"
           "                if( collector.GetCount() == 1 && !hasModifier() )")
    edit(root, sel, "PIN_POINTER_CONTROLLER* pinPointer", hit,
         "            // Pin-Pointer: nothing runs here unless the feature is switched on.\n"
         "            PIN_POINTER_CONTROLLER* pinPointer = nullptr;\n\n"
         "            if( SCH_EDIT_FRAME* schFrame = dynamic_cast<SCH_EDIT_FRAME*>( m_frame ) )\n"
         "            {\n"
         "                pinPointer = schFrame->GetPinPointer();\n\n"
         "                if( pinPointer && !pinPointer->IsEnabled() )\n"
         "                    pinPointer = nullptr;\n"
         "            }\n\n", where="before")
    edit(root, sel, "pinPointer->OnMotion( &collector",
         "                narrowSelection( collector, evt->Position(), false, false, nullptr );\n\n"
         "                if( collector.GetCount() == 1 && !hasModifier() )",
         "                if( pinPointer )\n"
         "                    pinPointer->OnMotion( &collector, evt->Position() );\n\n", where="before")
    edit(root, sel, "pinPointer->OnMotion( nullptr",
         "                        rolloverItemId = collector[0]->m_Uuid;\n                    }\n                }\n            }\n",
         "            else if( pinPointer )\n            {\n"
         "                pinPointer->OnMotion( nullptr, evt->Position() );\n            }\n")

    # ---- build -----------------------------------------------------------------------------
    edit(root, "eeschema/CMakeLists.txt", "widgets/panel_pin_pointer.cpp",
         "    widgets/panel_remote_symbol.cpp\n",
         "    widgets/panel_pin_pointer.cpp\n    pin_pointer/pin_pointer_controller.cpp\n"
         "    pin_pointer/pin_pointer_query.cpp\n")
    edit(root, "eeschema/CMakeLists.txt", "pin_pointer/pin_pointer_query.cpp",
         "    pin_pointer/pin_pointer_controller.cpp\n", "    pin_pointer/pin_pointer_query.cpp\n")
    edit(root, "eeschema/CMakeLists.txt", "pin_pointer/pin_pointer_placer.cpp",
         "    pin_pointer/pin_pointer_controller.cpp\n", "    pin_pointer/pin_pointer_placer.cpp\n")
    edit(root, "eeschema/CMakeLists.txt", "pin_pointer/engine",
         "message( STATUS \"Including 3Dconnexion SpaceMouse navigation support in eeschema\" )\n",
         "# Pin-Pointer: on-canvas pin suggestions (pure C++ engine, no wx)\n"
         "add_subdirectory( pin_pointer/engine )\n"
         "target_link_libraries( eeschema_kiface_objects PUBLIC pinpointer_engine )\n\n", where="before")

    print("changed:" if changed else "already applied (no changes)")
    for c in changed:
        print("  ", c)


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    main(Path(sys.argv[1]).resolve())
