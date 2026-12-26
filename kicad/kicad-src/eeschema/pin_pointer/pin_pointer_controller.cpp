/*
 * This program source code file is part of KiCad, a free EDA CAD application.
 *
 * Copyright The KiCad Developers, see AUTHORS.txt for contributors.
 *
 * This program is free software; you can redistribute it and/or modify it
 * under the terms of the GNU General Public License as published by the
 * Free Software Foundation; either version 3 of the License, or (at your
 * option) any later version.
 *
 * This program is distributed in the hope that it will be useful,
 * but WITHOUT ANY WARRANTY; without even the implied warranty of
 * MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the GNU
 * General Public License for more details.
 *
 * You should have received a copy of the GNU General Public License
 * along with this program.  If not, see <https://www.gnu.org/licenses/>.
 */

#include <pin_pointer/pin_pointer_controller.h>

#include <pin_pointer/engine/pp_text.h>

#include <advanced_config.h>
#include <connectivity/conn_facade.h>
#include <eeschema_settings.h>
#include <undo_redo_container.h>
#include <base_units.h>
#include <paths.h>
#include <pin_pointer/pin_pointer_placer.h>
#include <pin_pointer/pin_pointer_query.h>
#include <sch_draw_panel.h>
#include <schematic.h>
#include <view/view.h>
#include <sch_collectors.h>
#include <sch_edit_frame.h>
#include <sch_pin.h>
#include <sch_symbol.h>
#include <widgets/panel_pin_pointer.h>

#include <algorithm>
#include <set>
#include <chrono>
#include <cmath>
#include <fstream>

#include <nlohmann/json.hpp>

#include <wx/filename.h>
#include <wx/log.h>
#include <wx/stopwatch.h>
#include <wx/utils.h>


/// wxLogTrace mask: WXTRACE=KICAD_PIN_POINTER
static const wxChar* const traceMask = wxT( "KICAD_PIN_POINTER" );


PIN_POINTER_CONTROLLER::PIN_POINTER_CONTROLLER( SCH_EDIT_FRAME* aFrame, PANEL_PIN_POINTER* aPanel ) :
        m_frame( aFrame ),
        m_panel( aPanel ),
        m_enabled( false ),
        m_modelTried( false ),
        m_hoverPin( niluuid )
{
    // KiCad's own switch for console traces in release builds also turns on this feature's mask.
    if( wxGetEnv( wxS( "KICAD_ENABLE_WXTRACE" ), nullptr ) )
        wxLog::AddTraceMask( traceMask );

    EESCHEMA_SETTINGS* cfg = m_frame->eeconfig();
    m_enabled = cfg && cfg->m_PinPointer.enabled;

    m_panel->SetSuggestionsEnabled( m_enabled );
    m_panel->ShowIdle( m_enabled ? _( "Hover a chip pin to see suggestions." )
                                 : _( "Turn Pin-Pointer on, then hover a chip pin." ) );

    // The panel is a child of the frame; its command events propagate here through the frame.
    m_frame->Bind( EVT_PIN_POINTER_ENABLE, &PIN_POINTER_CONTROLLER::onEnableEvent, this );
    m_frame->Bind( EVT_PIN_POINTER_ACCEPT, &PIN_POINTER_CONTROLLER::onAcceptEvent, this );
    m_frame->Bind( EVT_PIN_POINTER_PREVIEW, &PIN_POINTER_CONTROLLER::onPreviewEvent, this );
    m_frame->Bind( EVT_PIN_POINTER_ESSENTIALS, &PIN_POINTER_CONTROLLER::onEssentialsEvent, this );

    startDumpIfRequested();
}


PIN_POINTER_CONTROLLER::~PIN_POINTER_CONTROLLER()
{
    m_frame->Unbind( EVT_PIN_POINTER_ENABLE, &PIN_POINTER_CONTROLLER::onEnableEvent, this );
    m_frame->Unbind( EVT_PIN_POINTER_ACCEPT, &PIN_POINTER_CONTROLLER::onAcceptEvent, this );
    m_frame->Unbind( EVT_PIN_POINTER_PREVIEW, &PIN_POINTER_CONTROLLER::onPreviewEvent, this );
    m_frame->Unbind( EVT_PIN_POINTER_ESSENTIALS, &PIN_POINTER_CONTROLLER::onEssentialsEvent, this );
}


void PIN_POINTER_CONTROLLER::startDumpIfRequested()
{
    if( !wxGetEnv( wxS( "KICAD_PINPOINTER_DUMP" ), &m_dumpPath ) || m_dumpPath.IsEmpty() )
        return;

    m_dumpTimer = std::make_unique<wxTimer>( this );
    Bind( wxEVT_TIMER, &PIN_POINTER_CONTROLLER::onDumpTimer, this, m_dumpTimer->GetId() );
    m_dumpTimer->Start( 1500 );
}


void PIN_POINTER_CONTROLLER::onDumpTimer( wxTimerEvent& )
{
    ++m_dumpTicks;
    SCH_SCREEN* screen = m_frame->GetScreen();
    const bool  loaded = screen && !screen->Items().OfType( SCH_SYMBOL_T ).empty();

    // Wait one more tick after the symbols appear so connectivity is settled; give up on a sheet that never loads.
    if( loaded && m_dumpSheetSeen )
    {
        m_dumpTimer->Stop();
        runDump();
        m_frame->Close( true );
    }
    else if( loaded )
    {
        m_dumpSheetSeen = true;
    }
    else if( m_dumpTicks > 40 )
    {
        m_dumpTimer->Stop();
        m_frame->Close( true );
    }
}


void PIN_POINTER_CONTROLLER::runDump()
{
    using json = nlohmann::json;

    if( !EnsureModel() )
        return;

    SCH_SCREEN*           screen = m_frame->GetScreen();
    const SCH_SHEET_PATH& sheet = m_frame->GetCurrentSheet();
    const wxString        file = wxFileName( screen->GetFileName() ).GetFullName();

    PIN_POINTER_QUERY_BUILDER builder( m_frame->Schematic(), m_model->anchors, file );
    std::ofstream             out( m_dumpPath.ToStdString(), std::ios::app );

    for( SCH_ITEM* item : screen->Items().OfType( SCH_SYMBOL_T ) )
    {
        SCH_SYMBOL* symbol = static_cast<SCH_SYMBOL*>( item );

        for( SCH_PIN* pin : symbol->GetPins( &sheet ) )
        {
            if( pin->IsConnectable() )
                ensureConnectivity( *pin );

            std::optional<PP_QUERY> query = builder.Build( *pin, sheet );

            if( !query )
                continue;

            PP_RESULT result = m_engine->Suggest( *query );
            json      line;
            line["file"] = file.ToStdString();
            line["chip_ref"] = query->chipRef;
            line["chip_key"] = query->chipKey;
            line["pin_number"] = pin->GetShownNumber().ToStdString();
            line["pin_key"] = query->pinKey;
            line["board"] = query->boardParts.size();
            line["abstain"] = result.abstain;

            json attach = json::object();

            for( const auto& [pinKey, labels] : query->attachmentsByPin )
            {
                std::vector<std::string> sorted = labels;
                std::sort( sorted.begin(), sorted.end() );
                attach[pinKey] = sorted;
            }

            line["attach"] = attach;

            // the cross-pin context the model reads: every part on the chip, once (label and the pins it touches)
            json parts = json::array();

            for( const PP_CHIP_PART& part : query->chipParts )
            {
                std::vector<std::string> pins = part.pins;
                std::sort( pins.begin(), pins.end() );
                parts.push_back( { { "label", part.label }, { "pins", pins } } );
            }

            std::sort( parts.begin(), parts.end(), []( const json& a, const json& b ) { return a.dump() < b.dump(); } );
            line["parts"] = parts;

            json top = json::array();

            for( const PP_SUGGESTION& s : result.top3 )
                top.push_back( s.cand.label );

            line["top"] = top;

            json flags = json::array();

            for( const PP_FLAG& flag : result.flags )
                flags.push_back( flag.pin + ":" + flag.expected );

            line["flags"] = flags;
            out << line.dump() << "\n";
        }
    }
}


wxString PIN_POINTER_CONTROLLER::FindModelPath()
{
    wxString fromEnv;

    if( wxGetEnv( wxS( "KICAD_PINPOINTER_MODEL" ), &fromEnv ) && wxFileName::FileExists( fromEnv ) )
        return fromEnv;

    wxFileName stock( PATHS::GetStockDataPath(), wxEmptyString );
    stock.AppendDir( wxS( "pinpointer" ) );
    // The context model first; the older bundle (no cross-pin context) still works.
    for( const wxString& name : { wxString( wxS( "pinpointer-model-v3.json" ) ), wxString( wxS( "pinpointer-model-v2.json" ) ) } )
    {
        stock.SetFullName( name );

        if( stock.FileExists() )
            return stock.GetFullPath();
    }

    return wxString();
}


bool PIN_POINTER_CONTROLLER::EnsureModel()
{
    if( m_engine )
        return true;

    if( m_modelTried )
        return false;

    m_modelTried = true;

    wxString path = FindModelPath();

    if( path.IsEmpty() )
    {
        m_panel->SetStatus( _( "Model file not found. Install pinpointer-model-v3.json into the KiCad data "
                               "directory (pinpointer folder) or set KICAD_PINPOINTER_MODEL." ) );
        return false;
    }

    wxStopWatch watch;
    std::string error;

    m_model = PP_MODEL::LoadFile( path.ToStdString(), &error );

    if( !m_model )
    {
        m_panel->SetStatus( wxString::Format( _( "Could not load the model: %s" ), wxString::FromUTF8( error ) ) );
        return false;
    }

    m_engine = std::make_unique<PP_ENGINE>( *m_model );
    wxLogTrace( traceMask, wxS( "model loaded from %s in %ld ms" ), path, watch.Time() );
    m_panel->SetStatus( wxString::Format( _( "Model ready (%ld ms)" ), watch.Time() ) );
    return true;
}


void PIN_POINTER_CONTROLLER::SetEnabled( bool aEnabled )
{
    wxLogTrace( traceMask, wxS( "SetEnabled( %d )" ), aEnabled );
    m_enabled = aEnabled;
    m_hoverPin = niluuid;
    m_builder.reset();   // facts cached while off may be stale

    if( EESCHEMA_SETTINGS* cfg = m_frame->eeconfig() )
        cfg->m_PinPointer.enabled = aEnabled;

    m_panel->SetSuggestionsEnabled( aEnabled );

    if( aEnabled )
    {
        EnsureModel();
        m_panel->ShowIdle( _( "Hover a chip pin to see suggestions." ) );
    }
    else
    {
        m_panel->ShowIdle( _( "Turn Pin-Pointer on, then hover a chip pin." ) );
        m_panel->SetStatus( wxEmptyString );
    }

    // The menu and toolbar check marks follow through the frame's UI conditions on the next update.
}


void PIN_POINTER_CONTROLLER::Invalidate()
{
    if( m_builder )
        m_builder->Invalidate();

    clearGhost();
    m_targetSymbol = niluuid;
    m_lastResult = PP_RESULT();
    m_hoverPin = niluuid;   // show the pin again with fresh facts if the pointer is still on it
}


SCH_PIN* PIN_POINTER_CONTROLLER::targetPin() const
{
    if( m_targetSymbol == niluuid )
        return nullptr;

    SCH_SHEET_PATH sheet;
    SCH_ITEM*      item = m_frame->Schematic().ResolveItem( m_targetSymbol, &sheet, true );

    if( !item || item->Type() != SCH_SYMBOL_T )
        return nullptr;

    return static_cast<SCH_SYMBOL*>( item )->GetPin( m_targetPinNumber );
}


void PIN_POINTER_CONTROLLER::clearGhost( bool aRefresh )
{
    if( !m_ghost )
        return;

    if( KIGFX::VIEW* view = m_frame->GetCanvas() ? m_frame->GetCanvas()->GetView() : nullptr )
    {
        view->ClearPreview();
        view->ShowPreview( false );
    }

    m_ghost.reset();

    if( aRefresh && m_frame->GetCanvas() )
        m_frame->GetCanvas()->Refresh();
}


void PIN_POINTER_CONTROLLER::PreviewSuggestion( int aIndex )
{
    using clock = std::chrono::steady_clock;
    auto ms = []( clock::time_point a, clock::time_point b ) { return std::chrono::duration<double, std::milli>( b - a ).count(); };

    const auto t0 = clock::now();

    clearGhost( false );   // repainted once, by whoever asked for the new preview

    const auto t1 = clock::now();
    SCH_PIN*   pin = targetPin();

    if( !pin || aIndex < 0 || aIndex >= static_cast<int>( m_lastResult.top3.size() ) )
        return;

    wxString                  why;
    PIN_POINTER_PLACER        placer( m_frame );
    std::unique_ptr<PIN_POINTER_PLACEMENT> plan = placer.Plan( *pin, m_lastResult.top3[aIndex], &why );

    if( !plan )
    {
        m_panel->SetStatus( why );
        return;
    }

    const auto   t2 = clock::now();
    KIGFX::VIEW* view = m_frame->GetCanvas()->GetView();
    view->ClearPreview();

    for( const std::unique_ptr<SCH_ITEM>& item : plan->items )
        view->AddToPreview( item.get(), false );   // the plan keeps ownership

    view->ShowPreview( true );
    const auto t3 = clock::now();
    m_ghost = std::move( plan );
    // No forced repaint here (it costs ~10 ms): like the placement tools, let the view repaint what changed.
    const auto t4 = clock::now();
    wxLogTrace( traceMask, wxS( "ghost %d: %s (%.2f ms; clear %.2f plan %.2f view %.2f refresh %.2f)" ), aIndex,
                m_ghost->summary, ms( t0, t4 ), ms( t0, t1 ), ms( t1, t2 ), ms( t2, t3 ), ms( t3, t4 ) );
}


bool PIN_POINTER_CONTROLLER::AcceptSuggestion( int aIndex )
{
    SCH_PIN* pin = targetPin();

    if( !m_enabled || !pin || aIndex < 0 || aIndex >= static_cast<int>( m_lastResult.top3.size() ) )
        return false;

    const PP_SUGGESTION suggestion = m_lastResult.top3[aIndex];
    const KIID          symbol = m_targetSymbol;
    const wxString      number = m_targetPinNumber;

    clearGhost();   // the plan is rebuilt from the schematic as it is now

    wxString                               why;
    PIN_POINTER_PLACER                     placer( m_frame );
    std::unique_ptr<PIN_POINTER_PLACEMENT> plan = placer.Plan( *pin, suggestion, &why );

    if( !plan )
    {
        wxLogTrace( traceMask, wxS( "refused %s" ), why );
        m_panel->SetStatus( why );
        return false;
    }

    const wxString summary = plan->summary;

    if( !placer.Commit( *plan ) )
        return false;

    wxLogTrace( traceMask, wxS( "placed %s" ), summary );

    // The commit invalidated the cached facts; read the pin again so the panel reflects the new part.
    m_targetSymbol = symbol;
    m_targetPinNumber = number;

    if( SCH_PIN* again = targetPin() )
        suggestFor( *again, false );

    m_panel->SetStatus( wxString::Format( _( "Placed %s" ), summary ) );
    return true;
}


std::vector<std::pair<PP_NEED, wxString>> PIN_POINTER_CONTROLLER::missingEssentials( SCH_SYMBOL& aChip )
{
    std::vector<std::pair<PP_NEED, wxString>> missing;

    if( !m_builder || !EnsureModel() )
        return missing;

    const SCH_SHEET_PATH&     sheet = m_frame->GetCurrentSheet();
    PIN_POINTER_PLACER        placer( m_frame );
    std::vector<SCH_PIN*>     pins = aChip.GetPins( &sheet );
    std::vector<PP_PIN_FACTS> facts;
    std::vector<wxString>     numbers;
    std::set<std::pair<int, int>> seen;
    std::string               chipKey;

    // Stacked pins share one connection point: keep the visible one.
    std::stable_partition( pins.begin(), pins.end(), []( const SCH_PIN* aPin ) { return aPin->IsVisible(); } );

    for( SCH_PIN* pin : pins )
    {
        if( !seen.insert( { pin->GetPosition().x, pin->GetPosition().y } ).second )
            continue;

        std::optional<PP_QUERY> query = m_builder->Build( *pin, sheet );

        if( !query )
            continue;

        chipKey = query->chipKey;
        PP_PIN_FACTS fact{ query->pinKey, pin->GetShownName().ToStdString(), {}, placer.IsPowered( *pin ) };

        for( const PP_ATTACHMENT& attachment : query->netAttachments )
            fact.netLabels.push_back( attachment.label );

        facts.push_back( std::move( fact ) );
        numbers.push_back( pin->GetNumber() );
    }

    for( PP_NEED& need : m_model->rules.Essentials( chipKey, facts ) )
    {
        const wxString number = numbers[need.pin];
        missing.emplace_back( std::move( need ), number );
    }

    return missing;
}


void PIN_POINTER_CONTROLLER::showEssentials( SCH_SYMBOL& aChip )
{
    const std::vector<std::pair<PP_NEED, wxString>> missing = missingEssentials( aChip );
    wxString                                        details;
    std::string                                     chipKey;

    for( const auto& [need, number] : missing )
    {
        SCH_PIN* pin = aChip.GetPin( number );
        details += wxString::Format( wxS( "%s: %s%s\n" ), pin ? pin->GetShownName() : number,
                                     wxString::FromUTF8( need.label.empty() ? need.rail : need.value ),
                                     need.why.empty() ? wxString()
                                                      : wxS( " (" ) + wxString::FromUTF8( need.why ) + wxS( ")" ) );
    }

    if( m_lastResult.chipKey.size() )
        details += wxS( "\n" ) + wxString::FromUTF8( m_model->rules.EssentialsSource( m_lastResult.chipKey ) );

    m_panel->SetEssentials( static_cast<int>( missing.size() ), details );

    if( !missing.empty() )
    {
        const wxPoint centre = m_panel->GetEssentialsCentre();
        wxLogTrace( traceMask, wxS( "essentials offered %zu at %d,%d" ), missing.size(), centre.x, centre.y );
    }
}


int PIN_POINTER_CONTROLLER::AddEssentials()
{
    if( !m_enabled || m_targetSymbol == niluuid )
        return 0;

    const KIID     symbolId = m_targetSymbol;
    const wxString hovered = m_targetPinNumber;

    auto chip = [&]() -> SCH_SYMBOL*
    {
        SCH_SHEET_PATH sheet;
        SCH_ITEM*      item = m_frame->Schematic().ResolveItem( symbolId, &sheet, true );
        return item && item->Type() == SCH_SYMBOL_T ? static_cast<SCH_SYMBOL*>( item ) : nullptr;
    };

    if( !chip() )
        return 0;

    const std::vector<std::pair<PP_NEED, wxString>> missing = missingEssentials( *chip() );
    PIN_POINTER_PLACER                              placer( m_frame );
    wxString                                        why;
    int                                             added = 0;
    int                                             failed = 0;

    clearGhost();

    for( const auto& [need, number] : missing )
    {
        SCH_SYMBOL* symbol = chip();   // every commit may have rebuilt what was derived from the sheet
        SCH_PIN*    pin = symbol ? symbol->GetPin( number ) : nullptr;

        if( !pin )
            continue;

        std::unique_ptr<PIN_POINTER_PLACEMENT> plan;

        if( need.label.empty() )
        {
            plan = placer.PlanPower( *pin, need.rail, &why );
        }
        else
        {
            std::vector<std::string> parts = PP_TEXT::Split( need.label, ':' );
            PP_SUGGESTION            suggestion;
            suggestion.cand.label = need.label;
            suggestion.partOrFamily = parts[0];
            suggestion.role = parts.size() > 1 ? parts[1] : std::string();
            suggestion.valueBucket = parts.size() > 2 ? parts[2] : std::string();
            suggestion.value = need.value;
            suggestion.supplyRail = need.rail;
            plan = placer.Plan( *pin, suggestion, &why );
        }

        if( plan && placer.Commit( *plan ) )
        {
            ++added;
        }
        else
        {
            ++failed;
            wxLogTrace( traceMask, wxS( "essential not placed on %s: %s" ), number, why );
        }
    }

    mergeUndoSteps( added );
    wxLogTrace( traceMask, wxS( "essentials: %d added, %d failed" ), added, failed );

    // Read the pin again so the panel reflects what is there now.
    m_targetSymbol = symbolId;
    m_targetPinNumber = hovered;

    if( SCH_PIN* again = targetPin() )
        suggestFor( *again, false );

    m_panel->SetStatus( failed ? wxString::Format( _( "Added %d essentials, %d did not fit: %s" ), added, failed, why )
                               : wxString::Format( _( "Added %d essentials. One Undo removes them all." ), added ) );
    return added;
}


void PIN_POINTER_CONTROLLER::mergeUndoSteps( int aCount )
{
    // Each part is committed on its own so that the next one is planned around it.  The schematic editor ignores
    // APPEND_UNDO, so the steps are folded into one here: one Undo takes back everything.
    if( aCount < 2 )
        return;

    std::vector<std::unique_ptr<PICKED_ITEMS_LIST>> steps;

    for( int i = 0; i < aCount; ++i )
    {
        if( PICKED_ITEMS_LIST* step = m_frame->PopCommandFromUndoList() )
            steps.emplace_back( step );
    }

    if( steps.empty() )
        return;

    PICKED_ITEMS_LIST* all = steps.back().release();   // the oldest
    steps.pop_back();

    for( auto step = steps.rbegin(); step != steps.rend(); ++step )
    {
        for( unsigned i = 0; i < ( *step )->GetCount(); ++i )
            all->PushItem( ( *step )->GetItemWrapper( i ) );

        ( *step )->ClearItemsList();   // the items now belong to the merged step
    }

    m_frame->PushCommandToUndoList( all );
}


void PIN_POINTER_CONTROLLER::onEssentialsEvent( wxCommandEvent& )
{
    AddEssentials();
    m_frame->GetCanvas()->SetFocus();   // the click left the keyboard on the panel: Ctrl+Z must reach the editor
}


void PIN_POINTER_CONTROLLER::Dismiss()
{
    if( m_targetSymbol == niluuid && !m_ghost )
        return;

    clearGhost();
    m_targetSymbol = niluuid;
    m_lastResult = PP_RESULT();
    m_hoverPin = niluuid;
    m_panel->ShowIdle( _( "Hover a chip pin to see suggestions." ) );
}


void PIN_POINTER_CONTROLLER::onAcceptEvent( wxCommandEvent& aEvent )
{
    AcceptSuggestion( aEvent.GetInt() );
    m_frame->GetCanvas()->SetFocus();   // so Ctrl+Z works straight after a click
}


void PIN_POINTER_CONTROLLER::onPreviewEvent( wxCommandEvent& aEvent )
{
    PreviewSuggestion( aEvent.GetInt() );

    // The pointer is over the panel, so no canvas event will repaint it: ask for that, or the preview stays invisible.
    if( m_frame->GetCanvas() )
        m_frame->GetCanvas()->Refresh();
}


void PIN_POINTER_CONTROLLER::onEnableEvent( wxCommandEvent& aEvent )
{
    SetEnabled( aEvent.GetInt() != 0 );
}


void PIN_POINTER_CONTROLLER::OnMotion( const SCH_COLLECTOR* aCollector, const VECTOR2I& aPos )
{
    // Of all pins under the cursor take the nearest one, but do not let a power symbol or power flag that sits
    // on (or right next to) a chip pin hide that pin: Pin-Pointer is about the chip's pins.  A power pin only
    // wins when it is clearly nearer than every ordinary pin.
    const SCH_PIN*          bestPin = nullptr;
    const SCH_PIN*          bestPower = nullptr;
    VECTOR2I::extended_type pinDist = 0;
    VECTOR2I::extended_type powerDist = 0;

    // Lets the end-to-end tests read the exact screen -> sheet mapping from any pointer position.
    wxLogTrace( traceMask, wxS( "motion %.4f,%.4f" ), schIUScale.IUTomm( aPos.x ), schIUScale.IUTomm( aPos.y ) );

    if( aCollector )
    {
        for( int ii = 0; ii < aCollector->GetCount(); ++ii )
        {
            const EDA_ITEM* item = ( *aCollector )[ii];

            if( item->Type() != SCH_PIN_T )
                continue;

            const SCH_PIN*          pin = static_cast<const SCH_PIN*>( item );
            const SCH_SYMBOL*       symbol = dynamic_cast<const SCH_SYMBOL*>( pin->GetParentSymbol() );
            VECTOR2I::extended_type dist = ( pin->GetPosition() - aPos ).SquaredEuclideanNorm();

            if( symbol && symbol->IsPower() )
            {
                if( !bestPower || dist < powerDist )
                {
                    bestPower = pin;
                    powerDist = dist;
                }
            }
            else if( !bestPin || dist < pinDist )
            {
                bestPin = pin;
                pinDist = dist;
            }
        }
    }

    const SCH_PIN* hovered = bestPin;

    if( bestPower )
    {
        const double margin = schIUScale.mmToIU( 1.0 );
        const double powerNear = std::sqrt( static_cast<double>( powerDist ) );
        const double pinNear = bestPin ? std::sqrt( static_cast<double>( pinDist ) ) : 0.0;

        if( !bestPin || powerNear + margin < pinNear )
            hovered = bestPower;
    }

    const KIID id = hovered ? hovered->m_Uuid : niluuid;

    if( id == m_hoverPin )
        return;

    m_hoverPin = id;

    if( !hovered )
    {
        // Leaving a pin keeps its suggestions (and ghost) so they can be accepted from the panel; a new pin,
        // Escape or an edit replaces them.
        if( m_targetSymbol == niluuid )
            m_panel->ShowIdle( _( "Hover a chip pin to see suggestions." ) );

        return;
    }

    wxString ref;

    if( const SCH_SYMBOL* symbol = dynamic_cast<const SCH_SYMBOL*>( hovered->GetParentSymbol() ) )
        ref = symbol->GetRef( &m_frame->GetCurrentSheet() );

    wxString title = ref + wxS( " \u00B7 " ) + hovered->GetShownNumber();
    wxString detail = hovered->GetShownName();

    if( !detail.IsEmpty() )
        detail += wxS( " " );

    detail += wxS( "(" ) + hovered->GetElectricalTypeName() + wxS( ")" );

    m_panel->ShowHoveredPin( title, detail );
    suggestFor( *hovered );
    wxLogTrace( traceMask, wxS( "hover %s %s at %.4f,%.4f" ), ref, hovered->GetShownNumber(),
                schIUScale.IUTomm( hovered->GetPosition().x ), schIUScale.IUTomm( hovered->GetPosition().y ) );
}


void PIN_POINTER_CONTROLLER::ensureConnectivity( const SCH_PIN& aPin )
{
    // KiCad can open an older file with a connection index that does not know the pins on screen until the first
    // edit rebuilds it: every pin then looks unconnected.  A connected schematic has an entry for every pin.
    if( !ADVANCED_CFG::GetCfg().m_ConnectivityEngine || m_frame->GetScreen() == m_rebuiltScreen )
        return;

    SCHEMATIC& schematic = m_frame->Schematic();

    if( schematic.Connectivity().GetSubgraphForItem( aPin.m_Uuid, m_frame->GetCurrentSheet().PathRef() ) )
        return;

    m_rebuiltScreen = m_frame->GetScreen();   // once per loaded sheet, whatever the outcome
    schematic.RebuildConnectivity();          // connectivity only: the schematic itself is not touched

    if( m_builder )
        m_builder->Invalidate();

    wxLogTrace( traceMask, wxS( "connection index did not know the pin: rebuilt" ) );
}


void PIN_POINTER_CONTROLLER::suggestFor( const SCH_PIN& aPin, bool aShowGhost )
{
    clearGhost();
    m_targetSymbol = niluuid;
    m_lastResult = PP_RESULT();

    if( !EnsureModel() )
        return;

    wxFileName file( m_frame->GetScreen() ? m_frame->GetScreen()->GetFileName() : wxString() );
    if( !m_builder || m_builderFile != file.GetFullName() )
    {
        m_builder = std::make_unique<PIN_POINTER_QUERY_BUILDER>( m_frame->Schematic(), m_model->anchors,
                                                                 file.GetFullName() );
        m_builderFile = file.GetFullName();
    }

    ensureConnectivity( aPin );

    PIN_POINTER_QUERY_BUILDER& builder = *m_builder;

    const auto t0 = std::chrono::steady_clock::now();

    std::optional<PP_QUERY> query = builder.Build( aPin, m_frame->GetCurrentSheet() );
    const double buildMs = std::chrono::duration<double, std::milli>( std::chrono::steady_clock::now() - t0 ).count();

    if( !query )
    {
        m_panel->ShowHoveredPin( m_panel->GetPinTitle(), m_panel->GetPinDetail(),
                                 _( "Pin-Pointer has no data for this part yet." ) );
        return;
    }

    PP_RESULT result = m_engine->Suggest( *query );
    const double ms = std::chrono::duration<double, std::milli>( std::chrono::steady_clock::now() - t0 ).count();
    result.latencyMs = ms;

    m_panel->ShowResult( result );

    if( const SCH_SYMBOL* symbol = dynamic_cast<const SCH_SYMBOL*>( aPin.GetParentSymbol() ) )
    {
        m_targetSymbol = symbol->m_Uuid;
        m_targetPinNumber = aPin.GetNumber();
        m_lastResult = result;

        if( aShowGhost && !result.abstain && !result.top3.empty() )
            PreviewSuggestion( 0 );

        showEssentials( *const_cast<SCH_SYMBOL*>( symbol ) );
    }

    m_panel->SetStatus( wxString::Format( _( "Suggested in %.1f ms" ), ms ) );
    wxLogTrace( traceMask, wxS( "suggest %s %s: %zu results in %.2f ms (query build %.2f ms)" ), query->chipRef,
                query->pinKey, result.top3.size(), ms, buildMs );

    if( wxLog::IsAllowedTraceMask( traceMask ) )
    {
        // Parity aid: the facts the engine was given, in a stable text form (compared with the Python builder).
        std::string byPin;

        for( const auto& [pin, labels] : query->attachmentsByPin )
        {
            std::vector<std::string> sorted = labels;
            std::sort( sorted.begin(), sorted.end() );
            byPin += pin + "=";

            for( const std::string& label : sorted )
                byPin += label + "|";

            byPin += ";";
        }

        std::string top;

        for( const PP_SUGGESTION& s : result.top3 )
            top += s.cand.label + " ";

        std::string flags;

        for( const PP_FLAG& flag : result.flags )
            flags += flag.pin + ":" + flag.expected + "|";

        wxLogTrace( traceMask, wxS( "query %s %s board=%zu flags=%s top=%s byPin=%s" ), query->chipRef,
                    query->pinKey, query->boardParts.size(), flags, top, byPin );
    }
}
