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

#include <pin_pointer/pin_pointer_placer.h>

#include <advanced_config.h>
#include <base_units.h>
#include <connection_graph.h>
#include <connectivity/conn_facade.h>
#include <lib_symbol.h>
#include <libraries/symbol_library_adapter.h>
#include <project_sch.h>
#include <sch_commit.h>
#include <sch_edit_frame.h>
#include <sch_junction.h>
#include <sch_label.h>
#include <sch_line.h>
#include <sch_pin.h>
#include <sch_screen.h>
#include <sch_sheet_path.h>
#include <sch_symbol.h>
#include <schematic.h>
#include <symbol.h>

#include <algorithm>
#include <chrono>
#include <cmath>
#include <map>
#include <set>

#include <wx/log.h>

PIN_POINTER_PLACEMENT::PIN_POINTER_PLACEMENT() = default;
PIN_POINTER_PLACEMENT::~PIN_POINTER_PLACEMENT() = default;


namespace
{
/// How a family of parts is wired to the chip pin.
enum class PART_SHAPE
{
    VERTICAL_TWO_PIN,    ///< resistor, capacitor, diode ...: one pin to the chip, the other to a rail
    HORIZONTAL_TWO_PIN,  ///< switch, crystal
    TRANSISTOR,          ///< base to the chip pin, emitter to ground
    CONNECTOR,           ///< pin 1 to the chip pin
    LIBRARY_PART         ///< an IC found in the libraries: placed, not wired
};

struct FAMILY
{
    const char* lib;
    const char* name;
    const char* prefix;
    PART_SHAPE  shape;
    const char* footprint;
    const char* value;     ///< value when the model has no better one
};

const std::map<std::string, FAMILY>& families()
{
    static const std::map<std::string, FAMILY> table = {
        { "resistor",  { "Device", "R", "R", PART_SHAPE::VERTICAL_TWO_PIN, "Resistor_SMD:R_0603_1608Metric", "10k" } },
        { "capacitor", { "Device", "C", "C", PART_SHAPE::VERTICAL_TWO_PIN, "Capacitor_SMD:C_0603_1608Metric", "100nF" } },
        { "inductor",  { "Device", "L", "L", PART_SHAPE::VERTICAL_TWO_PIN, "", "10uH" } },
        { "fuse",      { "Device", "Fuse", "F", PART_SHAPE::VERTICAL_TWO_PIN, "", "Fuse" } },
        { "ferrite",   { "Device", "L", "FB", PART_SHAPE::VERTICAL_TWO_PIN, "", "FB" } },
        { "led",       { "Device", "LED", "D", PART_SHAPE::VERTICAL_TWO_PIN, "LED_SMD:LED_0603_1608Metric", "LED" } },
        { "diode",     { "Device", "D", "D", PART_SHAPE::VERTICAL_TWO_PIN, "Diode_SMD:D_SOD-123", "1N4148" } },
        { "tvs_esd",   { "Device", "D", "D", PART_SHAPE::VERTICAL_TWO_PIN, "Diode_SMD:D_SOD-123", "PESD5V0" } },
        { "switch",    { "Switch", "SW_Push", "SW", PART_SHAPE::HORIZONTAL_TWO_PIN, "", "SW_Push" } },
        { "crystal",   { "Device", "Crystal", "Y", PART_SHAPE::HORIZONTAL_TWO_PIN, "", "16MHz" } },
        { "transistor", { "Device", "Q_NPN", "Q", PART_SHAPE::TRANSISTOR, "", "2N3904" } },
        { "connector", { "Connector_Generic", "Conn_01x02", "J", PART_SHAPE::CONNECTOR, "", "Conn_01x02" } },
    };

    return table;
}


/// Most common value for a suggestion label (same table as configs/footprints.yaml in the Python project).
const char* modalValue( const std::string& aLabel )
{
    static const std::map<std::string, const char*> table = {
        { "resistor:pullup:4.7k-10k", "10k" },        { "resistor:pullup:1k-4.7k", "4.7k" },
        { "resistor:pullup:10k-100k", "47k" },        { "resistor:pulldown:4.7k-10k", "10k" },
        { "resistor:pulldown:10k-100k", "10k" },      { "resistor:series:<100", "27" },
        { "resistor:series:100-1k", "330" },          { "capacitor:bypass_to_gnd:100nF-1µF", "100nF" },
        { "capacitor:bypass_to_gnd:1µF-10µF", "1uF" },
        { "capacitor:bypass_to_gnd:10µF-100µF", "22uF" },
        { "capacitor:crystal_load:<100pF", "22pF" },  { "led:indicator", "LED" },
        { "diode:esd_protection", "1N4148" },
    };

    auto it = table.find( aLabel );
    return it != table.end() ? it->second : nullptr;
}


/// Rail a part of this role hangs on: "+3V3", "GND" or empty.
std::string railForRole( const std::string& aRole )
{
    if( aRole == "pullup" )
        return "+3V3";

    static const std::set<std::string> toGround = { "pulldown",     "bypass_to_gnd", "crystal_load", "esd_protection",
                                                    "user_button", "reset_button",  "boot_select" };

    return toGround.count( aRole ) ? "GND" : "";
}


int mm( double aValue )
{
    return schIUScale.mmToIU( aValue );
}


int snapToGrid( int aIU )
{
    const double grid = schIUScale.mmToIU( 1.27 );
    return static_cast<int>( std::lround( std::round( aIU / grid ) * grid ) );
}


/// Lowest free number for @a aPrefix across every sheet, as the reference implementation does ("R1" fills a gap).
class REFERENCE_ALLOCATOR
{
public:
    explicit REFERENCE_ALLOCATOR( SCH_EDIT_FRAME* aFrame )
    {
        SCH_SHEET_LIST hierarchy = aFrame->Schematic().Hierarchy();

        for( const SCH_SHEET_PATH& path : hierarchy )
        {
            if( !path.LastScreen() )
                continue;

            for( SCH_ITEM* item : path.LastScreen()->Items().OfType( SCH_SYMBOL_T ) )
                m_used.insert( static_cast<SCH_SYMBOL*>( item )->GetRef( &path ).ToStdString() );
        }
    }

    wxString Next( const std::string& aPrefix, int aDigits )
    {
        for( int n = 1;; ++n )
        {
            wxString ref = wxString::Format( wxS( "%s%0*d" ), aPrefix, aDigits, n );

            // A reference such as R05 and R5 are different strings but the same number for a person: avoid both.
            wxString plain = wxString::Format( wxS( "%s%d" ), aPrefix, n );

            if( !m_used.count( ref.ToStdString() ) && !m_used.count( plain.ToStdString() ) )
            {
                m_used.insert( ref.ToStdString() );
                return ref;
            }
        }
    }

private:
    std::set<std::string> m_used;
};


SCH_PIN* pinByNameOrNumber( SCH_SYMBOL& aSymbol, const SCH_SHEET_PATH& aSheet, const wxString& aKey )
{
    for( SCH_PIN* pin : aSymbol.GetPins( &aSheet ) )
    {
        if( pin->GetNumber() == aKey || pin->GetName() == aKey )
            return pin;
    }

    return nullptr;
}


/// The pin with the largest (or smallest) coordinate along an axis.
SCH_PIN* extremePin( SCH_SYMBOL& aSymbol, const SCH_SHEET_PATH& aSheet, bool aVertical, bool aMax )
{
    SCH_PIN* best = nullptr;

    for( SCH_PIN* pin : aSymbol.GetPins( &aSheet ) )
    {
        const int v = aVertical ? pin->GetPosition().y : pin->GetPosition().x;
        const int b = best ? ( aVertical ? best->GetPosition().y : best->GetPosition().x ) : 0;

        if( !best || ( aMax ? v > b : v < b ) )
            best = pin;
    }

    return best;
}


/// How careful the free-room test is.
enum class ROOM
{
    CLEAN,      ///< nothing at all in the way, text and labels included
    ELECTRICAL  ///< only things that would connect or overlap a part: wires, parts, junctions; text may be crossed
};


bool blocks( const SCH_ITEM* aItem, ROOM aRoom, const std::vector<VECTOR2I>& aExemptWireEnds )
{
    switch( aItem->Type() )
    {
    case SCH_NO_CONNECT_T:
        // A no-connect flag on the pin being wired is removed by the same commit: not in the way.
        for( const VECTOR2I& end : aExemptWireEnds )
        {
            if( aItem->GetPosition() == end )
                return false;
        }

        return true;

    case SCH_SYMBOL_T:
    case SCH_SHEET_T:
    case SCH_JUNCTION_T: return true;

    case SCH_LINE_T:
    {
        // The pin's own wire may share the first millimetres with ours: it is the same net.
        const SCH_LINE* line = static_cast<const SCH_LINE*>( aItem );

        for( const VECTOR2I& end : aExemptWireEnds )
        {
            if( line->GetStartPoint() == end || line->GetEndPoint() == end )
                return false;
        }

        return true;
    }

    case SCH_LABEL_T:
    case SCH_GLOBAL_LABEL_T:
    case SCH_HIER_LABEL_T:
    case SCH_DIRECTIVE_LABEL_T:
    case SCH_TEXT_T:
    case SCH_TEXTBOX_T: return aRoom == ROOM::CLEAN;

    default: return false;
    }
}


/// What the schematic already calls the net of a pin.
struct PIN_NET
{
    wxString                     name;
    const SCH_ITEM*              driver = nullptr;
    std::vector<const SCH_ITEM*> items;        ///< everything on the net, on every sheet it reaches
    std::set<const SCH_ITEM*>    localItems;   ///< what is wired to the pin itself
};


PIN_NET netOfPin( SCHEMATIC& aSchematic, const SCH_PIN& aPin, const SCH_SHEET_PATH& aSheet )
{
    PIN_NET result;

    if( ADVANCED_CFG::GetCfg().m_ConnectivityEngine )   // KiCad 11's engine (the default)
    {
        std::optional<SCH_CONNECTIVITY::NET_VIEW> view =
                aSchematic.Connectivity().GetSubgraphForItem( aPin.m_Uuid, aSheet.PathRef() );

        if( !view )
            return result;

        result.name = view->Name();
        result.driver = view->Driver();

        for( SCH_ITEM* item : view->Items() )
        {
            result.items.push_back( item );
            result.localItems.insert( item );
        }

        if( std::optional<SCH_CONNECTIVITY::NET_GROUP> group = aSchematic.Connectivity().NetByName( result.name ) )
        {
            for( const SCH_CONNECTIVITY::NET_VIEW& instance : group->instances )
            {
                for( SCH_ITEM* item : instance.Items() )
                    result.items.push_back( item );
            }
        }
    }
    else if( CONNECTION_GRAPH* graph = aSchematic.ConnectionGraph() )
    {
        CONNECTION_SUBGRAPH* subgraph = graph->GetSubgraphForItemOnSheet( const_cast<SCH_PIN*>( &aPin ), aSheet );

        if( !subgraph )
            return result;

        result.name = subgraph->GetNetName();
        result.driver = subgraph->GetDriver();

        for( SCH_ITEM* item : subgraph->GetItems() )
            result.localItems.insert( item );

        for( CONNECTION_SUBGRAPH* sub : graph->GetAllSubgraphs( result.name ) )
        {
            for( SCH_ITEM* item : sub->GetItems() )
                result.items.push_back( item );
        }
    }

    return result;
}


wxString g_lastBlocker;   ///< what stopped the last free-room test (diagnostics only)


bool areaIsFree( const SCH_SCREEN& aScreen, const BOX2I& aBox, ROOM aRoom, const SCH_ITEM* aIgnore,
                 const std::vector<VECTOR2I>& aExemptWireEnds = {} )
{
    BOX2I box = aBox;
    box.Inflate( mm( 0.5 ) );

    for( const SCH_ITEM* item : aScreen.Items().Overlapping( box ) )
    {
        if( item != aIgnore && blocks( item, aRoom, aExemptWireEnds ) )
        {
            g_lastBlocker = wxString::Format( wxS( "%s at %.2f,%.2f" ), item->GetClass(),
                                              schIUScale.IUTomm( item->GetPosition().x ),
                                              schIUScale.IUTomm( item->GetPosition().y ) );
            return false;
        }
    }

    return true;
}


BOX2I wireBox( const VECTOR2I& aA, const VECTOR2I& aB )
{
    BOX2I box( aA, VECTOR2I( 0, 0 ) );
    box.Merge( aB );
    return box;
}
} // namespace


PIN_POINTER_PLACER::PIN_POINTER_PLACER( SCH_EDIT_FRAME* aFrame ) :
        m_frame( aFrame )
{
}


std::unique_ptr<PIN_POINTER_PLACEMENT> PIN_POINTER_PLACER::Plan( const SCH_PIN& aTarget,
                                                                const PP_SUGGESTION& aSuggestion,
                                                                wxString* aWhyNot ) const
{
    auto fail = [&]( const wxString& aReason ) -> std::unique_ptr<PIN_POINTER_PLACEMENT>
    {
        if( aWhyNot )
            *aWhyNot = aReason;

        return nullptr;
    };

    auto mark = std::chrono::steady_clock::now();
    auto lap = [&]() -> double
    {
        const auto now = std::chrono::steady_clock::now();
        const double ms = std::chrono::duration<double, std::milli>( now - mark ).count();
        mark = now;
        return ms;
    };
    double               msLibs = 0, msPart = 0, msSearch = 0, msWires = 0;
    SCH_SCREEN*          screen = m_frame->GetScreen();
    const SCH_SHEET_PATH& sheet = m_frame->GetCurrentSheet();
    const SCH_SYMBOL*     chip = dynamic_cast<const SCH_SYMBOL*>( aTarget.GetParentSymbol() );

    if( !screen || !chip )
        return fail( _( "Nothing to attach to." ) );

    SYMBOL_LIBRARY_ADAPTER* adapter = PROJECT_SCH::SymbolLibAdapter( &m_frame->Prj() );

    if( !adapter )
        return fail( _( "The symbol libraries are not available." ) );

    // ---- which library symbol realises the suggestion ---------------------------------------------------
    const std::string& family = aSuggestion.partOrFamily;
    FAMILY             info{ "", "", "U", PART_SHAPE::LIBRARY_PART, "", "" };
    LIB_ID             libId;

    auto known = families().find( family );

    if( known != families().end() )
    {
        info = known->second;
        libId = LIB_ID( wxString::FromUTF8( info.lib ), wxString::FromUTF8( info.name ) );
    }
    else
    {
        for( const wxString& nickname : adapter->GetLibraryNames() )
        {
            if( adapter->SymbolExists( nickname, wxString::FromUTF8( family ) ) )
            {
                libId = LIB_ID( nickname, wxString::FromUTF8( family ) );
                info.name = family.c_str();
                break;
            }
        }

        if( !libId.IsValid() )
            return fail( wxString::Format( _( "'%s' is not in the installed symbol libraries." ),
                                           wxString::FromUTF8( family ) ) );
    }

    LIB_SYMBOL* libSymbol = m_frame->GetLibSymbol( libId );

    if( !libSymbol )
        return fail( wxString::Format( _( "Symbol %s could not be loaded." ), libId.GetUniStringLibId() ) );

    std::string rail = info.shape == PART_SHAPE::TRANSISTOR ? "GND" : railForRole( aSuggestion.role );
    const bool  fromAbove = rail == "+3V3";   // a pull-up hangs from its rail

    // The essentials name the rail their chip uses (VCC on an ATmega, not +3V3).
    if( fromAbove && !aSuggestion.supplyRail.empty() )
        rail = aSuggestion.supplyRail;
    LIB_SYMBOL*       railLib = nullptr;
    LIB_ID            railId;

    if( !rail.empty() && info.shape != PART_SHAPE::LIBRARY_PART )
    {
        railId = LIB_ID( wxS( "power" ), wxString::FromUTF8( rail ) );
        railLib = m_frame->GetLibSymbol( railId );

        if( !railLib )
            return fail( wxString::Format( _( "Power symbol %s could not be loaded." ), railId.GetUniStringLibId() ) );
    }

    msLibs = lap();

    // ---- side of the chip: away from the middle of its pins ---------------------------------------------
    const VECTOR2I target = aTarget.GetPosition();
    long long      sumX = 0;
    int            count = 0;

    for( SCH_PIN* pin : const_cast<SCH_SYMBOL*>( chip )->GetPins( &sheet ) )
    {
        sumX += pin->GetPosition().x;
        ++count;
    }

    const int dir = ( count == 0 || target.x <= sumX / count ) ? -1 : 1;

    // A pin on the top or bottom edge is left vertically first, as a person draws it: -1 up, +1 down, 0 a side pin.
    const PIN_ORIENTATION orientation = aTarget.PinDrawOrient( chip->GetTransform() );
    const int             outY = orientation == PIN_ORIENTATION::PIN_DOWN ? -1
                                 : orientation == PIN_ORIENTATION::PIN_UP ? 1
                                                                          : 0;

    // ---- the part ---------------------------------------------------------------------------------------
    auto plan = std::make_unique<PIN_POINTER_PLACEMENT>();
    REFERENCE_ALLOCATOR refs( m_frame );

    // Face the chip: a part whose wired pin is on its left needs mirroring when it sits left of the chip.
    const bool mirror = dir < 0 && ( info.shape == PART_SHAPE::TRANSISTOR || info.shape == PART_SHAPE::CONNECTOR );

    auto part = std::make_unique<SCH_SYMBOL>( *libSymbol, libId, &sheet, 1, 0, VECTOR2I( 0, 0 ),
                                              &m_frame->Schematic() );
    part->SetOrientation( SYM_ORIENT_0 + ( mirror ? SYM_MIRROR_Y : 0 ) );

    const wxString ref = refs.Next( info.prefix, 1 );
    part->SetRef( &sheet, ref );

    const char* modal = modalValue( aSuggestion.cand.label );
    wxString    value = modal ? wxString::FromUTF8( modal ) : wxString::FromUTF8( info.value );

    if( !aSuggestion.value.empty() )
        value = wxString::FromUTF8( aSuggestion.value );

    if( info.shape != PART_SHAPE::LIBRARY_PART )
    {
        part->SetValueFieldText( value );

        if( info.footprint[0] )
            part->SetFootprintFieldText( wxString::FromUTF8( info.footprint ) );
    }
    else
    {
        value = wxString::FromUTF8( family );
    }

    msPart = lap();

    // ---- which of its pins goes to the chip, which to the rail -------------------------------------------
    SCH_PIN* nearPin = nullptr;
    SCH_PIN* farPin = nullptr;

    // Which way a two-pin part lies is read from its pins: a diode or LED is drawn lengthways, a resistor upright.
    PART_SHAPE shape = info.shape;

    if( shape == PART_SHAPE::VERTICAL_TWO_PIN )
    {
        SCH_PIN* left = extremePin( *part, sheet, false, false );
        SCH_PIN* right = extremePin( *part, sheet, false, true );
        SCH_PIN* top = extremePin( *part, sheet, true, false );
        SCH_PIN* bottom = extremePin( *part, sheet, true, true );

        if( left && right && top && bottom
            && std::abs( right->GetPosition().x - left->GetPosition().x )
                       > std::abs( bottom->GetPosition().y - top->GetPosition().y ) )
        {
            shape = PART_SHAPE::HORIZONTAL_TWO_PIN;
        }
    }

    switch( shape )
    {
    case PART_SHAPE::VERTICAL_TWO_PIN:
    {
        SCH_PIN* top = extremePin( *part, sheet, true, false );
        SCH_PIN* bottom = extremePin( *part, sheet, true, true );

        // A pull-up hangs from +3V3 above it: its lower pin meets the chip.  Everything else hangs down.
        nearPin = fromAbove ? bottom : top;
        farPin = fromAbove ? top : bottom;
        break;
    }
    case PART_SHAPE::HORIZONTAL_TWO_PIN:
    {
        SCH_PIN* left = extremePin( *part, sheet, false, false );
        SCH_PIN* right = extremePin( *part, sheet, false, true );

        nearPin = dir < 0 ? right : left;
        farPin = dir < 0 ? left : right;
        break;
    }
    case PART_SHAPE::TRANSISTOR:
        nearPin = pinByNameOrNumber( *part, sheet, wxS( "B" ) );
        farPin = pinByNameOrNumber( *part, sheet, wxS( "E" ) );
        break;
    case PART_SHAPE::CONNECTOR: nearPin = pinByNameOrNumber( *part, sheet, wxS( "1" ) ); break;
    case PART_SHAPE::LIBRARY_PART: break;
    }

    if( info.shape != PART_SHAPE::LIBRARY_PART && !nearPin )
        return fail( _( "The symbol has no pin to connect." ) );

    // ---- the power symbol -------------------------------------------------------------------------------
    std::unique_ptr<SCH_SYMBOL> power;

    if( railLib && farPin )
    {
        power = std::make_unique<SCH_SYMBOL>( *railLib, railId, &sheet, 1, 0, VECTOR2I( 0, 0 ),
                                              &m_frame->Schematic() );
        power->SetRef( &sheet, refs.Next( "#PWR", 2 ) );
    }

    std::unique_ptr<SCH_SYMBOL> supply;   ///< sits on the part's chip-side pin and powers pin and part

    if( !aSuggestion.supplyRail.empty() && !fromAbove && nearPin && !IsPowered( aTarget ) )
    {
        const LIB_ID supplyId( wxS( "power" ), wxString::FromUTF8( aSuggestion.supplyRail ) );
        LIB_SYMBOL*  supplyLib = m_frame->GetLibSymbol( supplyId );

        if( !supplyLib )
            return fail( wxString::Format( _( "Power symbol %s could not be loaded." ), supplyId.GetUniStringLibId() ) );

        supply = std::make_unique<SCH_SYMBOL>( *supplyLib, supplyId, &sheet, 1, 0, VECTOR2I( 0, 0 ),
                                               &m_frame->Schematic() );
        supply->SetRef( &sheet, refs.Next( "#PWR", 2 ) );
    }

    const VECTOR2I nearOffset = nearPin ? nearPin->GetPosition() - part->GetPosition() : VECTOR2I( 0, 0 );
    const VECTOR2I farOffset = farPin ? farPin->GetPosition() - part->GetPosition() : VECTOR2I( 0, 0 );
    const int      railDrop = fromAbove ? -mm( 2.54 ) : mm( 2.54 );

    lap();

    // ---- find free room: distances x vertical offsets, clean room first, then crossing only text -------------
    struct PLACE_SPOT
    {
        VECTOR2I origin;                ///< where the part goes
        VECTOR2I wired;                 ///< where its chip-facing pin ends up
        bool     verticalFirst = false; ///< the wire leaves the pin vertically, then turns
    };

    auto cornerOf = [&]( const PLACE_SPOT& aSpot )
    {
        return aSpot.verticalFirst ? VECTOR2I( target.x, aSpot.wired.y ) : VECTOR2I( aSpot.wired.x, target.y );
    };

    const double distances[] = { 12.7, 17.78, 22.86, 27.94, 38.1, 50.8 };
    const double offsets[] = { 0.0, 7.62, -7.62, 12.7, -12.7, 17.78, -17.78, 25.4, -25.4 };

    // A pin that already has a wire: our first segment may run along it.
    std::vector<VECTOR2I> exempt = { target };

    // A part whose free pin is straight above/below its wired pin must not be approached from that side, or the
    // wire would run through the free pin and short the part.
    const VECTOR2I farFromNear = farPin ? farOffset - nearOffset : VECTOR2I( 0, 0 );
    const bool     stacked = farPin && std::abs( farFromNear.x ) <= mm( 0.6 ) && farFromNear.y != 0;

    auto roomAt = [&]( const PLACE_SPOT& aSpot, ROOM aRoom ) -> bool
    {
        const int dyShift = aSpot.wired.y - target.y;

        if( stacked && !aSpot.verticalFirst && dyShift != 0 && ( dyShift > 0 ) == ( farFromNear.y < 0 ) )
            return false;

        part->SetPosition( aSpot.origin );

        // Coming out of a top or bottom pin, nothing may hang back past that pin: a GND symbol on the first side
        // pin's row would block it for the next part.
        auto hangsBack = [&]( const BOX2I& aBox )
        {
            return aSpot.verticalFirst && ( outY < 0 ? aBox.GetBottom() > target.y : aBox.GetTop() < target.y );
        };

        const BOX2I body = part->GetBodyAndPinsBoundingBox();

        if( hangsBack( body ) || !areaIsFree( *screen, body, aRoom, nullptr ) )
            return false;

        if( power )
        {
            power->SetPosition( aSpot.origin + farOffset + VECTOR2I( 0, railDrop ) );

            if( hangsBack( power->GetBodyBoundingBox() ) )
                return false;

            if( !areaIsFree( *screen, power->GetBoundingBox(), aRoom, nullptr ) )
                return false;

            // the wire between the part's free pin and the power symbol
            if( !areaIsFree( *screen, wireBox( aSpot.origin + farOffset, aSpot.origin + farOffset
                                                                          + VECTOR2I( 0, railDrop ) ),
                             aRoom, nullptr ) )
                return false;
        }

        if( supply )
        {
            supply->SetPosition( aSpot.wired );

            if( !areaIsFree( *screen, supply->GetBodyBoundingBox(), aRoom, nullptr ) )
                return false;
        }

        if( nearPin )
        {
            // The wires must not run through other parts (the chip itself is where they start).
            const VECTOR2I corner = cornerOf( aSpot );

            if( !areaIsFree( *screen, wireBox( target, corner ), aRoom, chip, exempt ) )
                return false;

            if( aSpot.wired != corner
                && !areaIsFree( *screen, wireBox( corner, aSpot.wired ), aRoom, chip, exempt ) )
                return false;
        }

        return true;
    };

    PLACE_SPOT chosen{ VECTOR2I(), VECTOR2I(), false };
    bool       found = false;

    // Top and bottom pins: straight out of the pin, then sideways; nearest first.  Only an upright two-pin part can
    // sit on either side; the others are drawn facing the side they were oriented for.
    std::vector<std::pair<double, double>> upright;   // ( sideways, outwards ) in millimetres

    if( outY != 0 && nearPin )
    {
        for( double dx : { 12.7, 17.78, 22.86, 27.94, 38.1 } )
        {
            for( double rise : { 5.08, 10.16, 15.24, 17.78, 22.86, 27.94 } )
                upright.emplace_back( dx, rise );
        }

        std::stable_sort( upright.begin(), upright.end(),
                          []( const auto& a, const auto& b ) { return a.first + a.second < b.first + b.second; } );
    }

    for( ROOM room : { ROOM::CLEAN, ROOM::ELECTRICAL } )
    {
        for( const auto& [dx, rise] : upright )
        {
            for( int side : { dir, -dir } )
            {
                if( side != dir && shape != PART_SHAPE::VERTICAL_TWO_PIN )
                    continue;

                PLACE_SPOT spot;
                spot.wired = VECTOR2I( snapToGrid( target.x + side * mm( dx ) ), target.y + outY * mm( rise ) );
                spot.origin = spot.wired - nearOffset;
                spot.verticalFirst = true;

                if( roomAt( spot, room ) )
                {
                    chosen = spot;
                    found = true;
                    break;
                }
            }

            if( found )
                break;
        }

        if( found )
            break;

        for( double dx : distances )
        {
            for( double dy : offsets )
            {
                PLACE_SPOT spot;
                spot.wired = VECTOR2I( snapToGrid( target.x + dir * mm( dx ) ), target.y + mm( dy ) );
                spot.origin = nearPin ? spot.wired - nearOffset : spot.wired;

                if( roomAt( spot, room ) )
                {
                    chosen = spot;
                    found = true;
                    break;
                }

                if( room == ROOM::ELECTRICAL && dy == 0.0 )
                    wxLogTrace( wxS( "KICAD_PIN_POINTER" ), wxS( "no room dx=%.1f: blocked by %s" ), dx, g_lastBlocker );
            }

            if( found )
                break;
        }

        if( found )
            break;
    }

    // ---- no room for a wired connection: put the part in free space and join it to the pin by a net label ----
    // (what a person does on a crowded chip).  Both ends carry the same local label; the wire stub on the part
    // points away from its body.
    bool     labelled = false;
    bool     targetNamed = false;                ///< the pin's net already carries netName as a label
    bool     globalName = false;
    std::unique_ptr<SCH_SYMBOL> netPower;        ///< a copy of the power symbol that names the pin's net
    wxString netName;
    VECTOR2I stubEnd;
    int      partSpin = SPIN_STYLE::RIGHT;

    if( !found && nearPin )
    {
        const VECTOR2I stubDir = std::abs( nearOffset.x ) > std::abs( nearOffset.y )
                                         ? VECTOR2I( nearOffset.x < 0 ? -1 : 1, 0 )
                                         : VECTOR2I( 0, nearOffset.y < 0 ? -1 : 1 );
        const int      stubLen = mm( 5.08 );

        // One name per pin: the chip's pin name when it is unique on the chip, otherwise its number.
        wxString pinName = aTarget.GetShownName();
        int      sameName = 0;

        for( SCH_PIN* pin : const_cast<SCH_SYMBOL*>( chip )->GetPins( &sheet ) )
        {
            if( pin->GetShownName() == pinName )
                ++sameName;
        }

        wxString tail = ( sameName == 1 && !pinName.IsEmpty() && pinName != wxS( "~" ) ) ? pinName
                                                                                           : aTarget.GetShownNumber();
        tail.Replace( wxS( "~{" ), wxEmptyString );

        for( size_t ii = 0; ii < tail.length(); ++ii )
        {
            if( !wxIsalnum( tail[ii] ) )
                tail[ii] = '_';
        }

        netName = chip->GetRef( &sheet ) + wxS( "_" ) + tail;

        // Join a net under the name it already has: a second name for one net is an ERC warning.  The name may come
        // from any part of the net, not only the wire at the pin: a label or a power symbol elsewhere on it.
        const PIN_NET  net = netOfPin( m_frame->Schematic(), aTarget, sheet );
        const wxString bare = net.name.AfterLast( '/' );
        const SCH_LABEL_BASE* named = nullptr;
        const SCH_SYMBOL*     rail = nullptr;

        for( const SCH_ITEM* item : net.items )
        {
            if( item->Type() == SCH_LABEL_T || item->Type() == SCH_GLOBAL_LABEL_T || item->Type() == SCH_HIER_LABEL_T )
            {
                const SCH_LABEL_BASE* label = static_cast<const SCH_LABEL_BASE*>( item );

                if( label->GetText() == bare && ( !named || label == net.driver ) )
                    named = label;
            }
            else if( item->Type() == SCH_PIN_T )
            {
                // PWR_FLAG is a power symbol too, but names nothing: it never matches the net name.
                const SCH_SYMBOL* source =
                        dynamic_cast<const SCH_SYMBOL*>( static_cast<const SCH_PIN*>( item )->GetParentSymbol() );

                if( source && source->IsPower() && source->GetValueProp() == bare )
                    rail = source;
            }
        }

        if( rail )
        {
            netPower.reset( static_cast<SCH_SYMBOL*>( rail->Duplicate( false ) ) );
            netPower->SetOrientation( SYM_ORIENT_0 );
            netPower->SetRef( &sheet, refs.Next( "#PWR", 2 ) );
            netName = bare;
        }
        else if( named )
        {
            netName = named->GetText();
            globalName = named->Type() == SCH_GLOBAL_LABEL_T;
            targetNamed = net.localItems.count( named ) > 0;
        }

        wxLogTrace( wxS( "KICAD_PIN_POINTER" ), wxS( "join: net '%s', %zu items, label %d, power symbol %d" ), net.name,
                    net.items.size(), named ? 1 : 0, rail ? 1 : 0 );

        const int    labelWidth = mm( 1.5 * netName.length() + 2.0 );
        const double farDistances[] = { 12.7, 25.4, 38.1, 50.8, 76.2, 101.6 };
        const double farOffsets[] = { 0.0, 12.7, -12.7, 25.4, -25.4, 38.1, -38.1, 50.8, -50.8, 76.2, -76.2 };

        for( double dx : farDistances )
        {
            for( int side : { dir, -dir } )
            {
                for( double dy : farOffsets )
                {
                    PLACE_SPOT spot;
                    spot.wired = VECTOR2I( snapToGrid( target.x + side * mm( dx ) ), snapToGrid( target.y + mm( dy ) ) );
                    spot.origin = spot.wired - nearOffset;

                    const VECTOR2I end = spot.wired + stubDir * stubLen;
                    const int      spin = stubDir.x < 0 ? SPIN_STYLE::LEFT : SPIN_STYLE::RIGHT;
                    BOX2I          labelBox( end + VECTOR2I( spin == SPIN_STYLE::LEFT ? -labelWidth : 0, -mm( 1.5 ) ),
                                             VECTOR2I( labelWidth, mm( 3.0 ) ) );

                    part->SetPosition( spot.origin );

                    if( !areaIsFree( *screen, part->GetBodyAndPinsBoundingBox(), ROOM::CLEAN, nullptr ) )
                        continue;

                    if( !areaIsFree( *screen, wireBox( spot.wired, end ), ROOM::CLEAN, nullptr ) )
                        continue;

                    if( !areaIsFree( *screen, labelBox, ROOM::CLEAN, nullptr ) )
                        continue;

                    if( netPower )
                    {
                        netPower->SetPosition( end );

                        if( netPower->GetBodyBoundingBox().Intersects( part->GetBodyBoundingBox() )
                            || !areaIsFree( *screen, netPower->GetBoundingBox(), ROOM::CLEAN, nullptr ) )
                            continue;
                    }

                    if( power )
                    {
                        power->SetPosition( spot.origin + farOffset + VECTOR2I( 0, railDrop ) );

                        if( !areaIsFree( *screen, power->GetBoundingBox(), ROOM::CLEAN, nullptr )
                            || !areaIsFree( *screen,
                                            wireBox( spot.origin + farOffset,
                                                     spot.origin + farOffset + VECTOR2I( 0, railDrop ) ),
                                            ROOM::CLEAN, nullptr ) )
                            continue;
                    }

                    if( supply )
                    {
                        supply->SetPosition( end );

                        if( !areaIsFree( *screen, supply->GetBodyBoundingBox(), ROOM::CLEAN, nullptr ) )
                            continue;
                    }

                    // The label must not sit on the part's own free pin either.
                    if( farPin && labelBox.Contains( spot.origin + farOffset ) )
                        continue;

                    chosen = spot;
                    stubEnd = end;
                    partSpin = spin;
                    found = true;
                    labelled = true;
                    break;
                }

                if( found )
                    break;
            }

            if( found )
                break;
        }
    }

    if( !found )
        return fail( wxString::Format( _( "No free room next to %s.%s for this part." ),
                                       chip->GetRef( &sheet ), aTarget.GetShownNumber() ) );

    part->SetPosition( chosen.origin );

    if( power )
        power->SetPosition( chosen.origin + farOffset + VECTOR2I( 0, railDrop ) );

    if( supply )
        supply->SetPosition( labelled ? stubEnd : chosen.wired );

    msSearch = lap();

    // ---- wires ------------------------------------------------------------------------------------------
    // Segments first; then each is cut where an existing wire ends on it, so every connection is end to end,
    // and a junction is added where a wire joins from the side (a T).
    std::vector<std::pair<VECTOR2I, VECTOR2I>> segments;

    auto addSegment = [&]( const VECTOR2I& aFrom, const VECTOR2I& aTo )
    {
        if( aFrom != aTo )
            segments.emplace_back( aFrom, aTo );
    };

    if( nearPin && labelled )
    {
        addSegment( nearPin->GetPosition(), stubEnd );
    }
    else if( nearPin )
    {
        const VECTOR2I wiredPin = nearPin->GetPosition();
        const VECTOR2I corner = chosen.verticalFirst ? VECTOR2I( target.x, wiredPin.y )
                                                     : VECTOR2I( wiredPin.x, target.y );

        if( corner == wiredPin || corner == target )
        {
            addSegment( target, wiredPin );
        }
        else
        {
            addSegment( target, corner );
            addSegment( corner, wiredPin );
        }
    }

    if( power && farPin )
        addSegment( farPin->GetPosition(), power->GetPosition() );

    auto isWire = []( const SCH_ITEM* aItem )
    {
        return aItem->Type() == SCH_LINE_T && aItem->GetLayer() == LAYER_WIRE;
    };

    // Is @a aPt strictly inside the axis-aligned segment @a aA - @a aB ?
    auto insideSegment = []( const VECTOR2I& aA, const VECTOR2I& aB, const VECTOR2I& aPt )
    {
        if( aA.y == aB.y )
            return aPt.y == aA.y && aPt.x > std::min( aA.x, aB.x ) && aPt.x < std::max( aA.x, aB.x );

        return aPt.x == aA.x && aPt.y > std::min( aA.y, aB.y ) && aPt.y < std::max( aA.y, aB.y );
    };

    std::vector<std::unique_ptr<SCH_ITEM>> wires;
    std::vector<VECTOR2I>                  junctionPoints;
    bool                                   joinsAtTarget = false;

    for( const auto& [from, to] : segments )
    {
        const bool horizontal = from.y == to.y;

        // Cut points: ends of existing wires lying on this segment, ordered from its start.
        std::vector<VECTOR2I> cuts;

        for( SCH_ITEM* item : screen->Items().Overlapping( SCH_LINE_T, wireBox( from, to ) ) )
        {
            if( !isWire( item ) )
                continue;

            const SCH_LINE* line = static_cast<const SCH_LINE*>( item );

            for( const VECTOR2I& end : { line->GetStartPoint(), line->GetEndPoint() } )
            {
                if( insideSegment( from, to, end ) && std::find( cuts.begin(), cuts.end(), end ) == cuts.end() )
                {
                    cuts.push_back( end );

                    // A wire that ends on ours from the side makes a T, which needs a junction dot.
                    const bool otherHorizontal = line->GetStartPoint().y == line->GetEndPoint().y;

                    if( otherHorizontal != horizontal )
                        junctionPoints.push_back( end );
                }
            }
        }

        std::sort( cuts.begin(), cuts.end(),
                   [&]( const VECTOR2I& l, const VECTOR2I& r )
                   {
                       return ( l - from ).SquaredEuclideanNorm() < ( r - from ).SquaredEuclideanNorm();
                   } );

        std::vector<VECTOR2I> points = { from };
        points.insert( points.end(), cuts.begin(), cuts.end() );
        points.push_back( to );

        for( size_t ii = 0; ii + 1 < points.size(); ++ii )
        {
            const VECTOR2I& a = points[ii];
            const VECTOR2I& b = points[ii + 1];

            // Already drawn exactly like this: nothing to add.
            bool duplicate = false;

            for( SCH_ITEM* item : screen->Items().Overlapping( SCH_LINE_T, wireBox( a, b ) ) )
            {
                if( !isWire( item ) )
                    continue;

                const SCH_LINE* line = static_cast<const SCH_LINE*>( item );

                if( ( line->GetStartPoint() == a && line->GetEndPoint() == b )
                    || ( line->GetStartPoint() == b && line->GetEndPoint() == a ) )
                    duplicate = true;
            }

            if( duplicate )
                continue;

            if( a == target || b == target )
                joinsAtTarget = true;

            auto wire = std::make_unique<SCH_LINE>( a, LAYER_WIRE );
            wire->SetEndPoint( b );
            wire->SetParent( &m_frame->Schematic() );
            wires.push_back( std::move( wire ) );
        }
    }

    // A wire already ends on the pin and a new one leaves from it: three things meet there.
    if( joinsAtTarget && !screen->GetBusesAndWires( target, false ).empty() )
        junctionPoints.push_back( target );

    std::vector<std::unique_ptr<SCH_ITEM>> junctions;
    std::vector<VECTOR2I>                  madeJunctions;

    for( const VECTOR2I& pt : junctionPoints )
    {
        if( std::find( madeJunctions.begin(), madeJunctions.end(), pt ) != madeJunctions.end() )
            continue;

        if( !screen->Items().Overlapping( SCH_JUNCTION_T, pt, 0 ).empty() )
            continue;   // one is already there

        madeJunctions.push_back( pt );
        auto junction = std::make_unique<SCH_JUNCTION>( pt );
        junction->SetParent( &m_frame->Schematic() );
        junctions.push_back( std::move( junction ) );
    }

    // ---- assemble in a stable order: part, power symbol, wires, junction ---------------------------------
    std::vector<std::unique_ptr<SCH_ITEM>> ordered;
    ordered.push_back( std::move( part ) );

    if( power )
        ordered.push_back( std::move( power ) );

    for( auto& wire : wires )
        ordered.push_back( std::move( wire ) );

    const bool viaPowerSymbol = labelled && ( netPower || supply );

    if( labelled && supply )
    {
        // The same rail at the part and at the pin joins them and powers both.
        auto atPin = std::unique_ptr<SCH_SYMBOL>( static_cast<SCH_SYMBOL*>( supply->Duplicate( false ) ) );
        atPin->SetRef( &sheet, refs.Next( "#PWR", 2 ) );
        atPin->SetPosition( target );
        netName = supply->GetValueProp();
        ordered.push_back( std::move( supply ) );
        ordered.push_back( std::move( atPin ) );
    }
    else if( viaPowerSymbol )
    {
        ordered.push_back( std::move( netPower ) );
    }
    else if( labelled )
    {
        // The same text on the chip pin and at the end of the part's stub joins them.
        auto makeLabel = [&]( const VECTOR2I& aPos, int aSpin ) -> std::unique_ptr<SCH_LABEL_BASE>
        {
            std::unique_ptr<SCH_LABEL_BASE> label;

            if( globalName )
                label = std::make_unique<SCH_GLOBALLABEL>( aPos, netName );
            else
                label = std::make_unique<SCH_LABEL>( aPos, netName );

            label->SetSpinStyle( static_cast<SPIN_STYLE::SPIN>( aSpin ) );
            label->SetParent( &m_frame->Schematic() );
            return label;
        };

        ordered.push_back( makeLabel( stubEnd, partSpin ) );

        if( !targetNamed )
            ordered.push_back( makeLabel( target, dir < 0 ? SPIN_STYLE::LEFT : SPIN_STYLE::RIGHT ) );
    }

    if( supply )
        ordered.push_back( std::move( supply ) );

    for( auto& junction : junctions )
        ordered.push_back( std::move( junction ) );

    msWires = lap();
    plan->items = std::move( ordered );
    plan->newRefs.push_back( ref );
    wxLogTrace( wxS( "KICAD_PIN_POINTER" ), wxS( "plan: libs %.2f part %.2f search %.2f wires %.2f ms" ), msLibs, msPart,
                msSearch, msWires );

    if( nearPin )
    {
        for( SCH_ITEM* item : screen->Items().Overlapping( SCH_NO_CONNECT_T, target ) )
        {
            if( item->GetPosition() == target )
                plan->removals.push_back( item );
        }
    }

    wxString chipRef = chip->GetRef( &sheet );
    plan->summary = wxString::Format( wxS( "%s (%s) %s %s.%s" ), ref, value, _( "on" ), chipRef, aTarget.GetShownNumber() );

    if( viaPowerSymbol )
        plan->summary += wxString::Format( wxS( " %s %s" ), _( "via power symbol" ), netName );
    else if( labelled )
        plan->summary += wxString::Format( wxS( " %s %s" ), _( "via label" ), netName );

    return plan;
}


bool PIN_POINTER_PLACER::IsPowered( const SCH_PIN& aPin ) const
{
    const PIN_NET  net = netOfPin( m_frame->Schematic(), aPin, m_frame->GetCurrentSheet() );
    const wxString bare = net.name.AfterLast( '/' );

    for( const SCH_ITEM* item : net.items )
    {
        if( item->Type() != SCH_PIN_T )
            continue;

        const SCH_SYMBOL* source =
                dynamic_cast<const SCH_SYMBOL*>( static_cast<const SCH_PIN*>( item )->GetParentSymbol() );

        if( source && source->IsPower() && source->GetValueProp() == bare )
            return true;
    }

    return false;
}


std::unique_ptr<PIN_POINTER_PLACEMENT> PIN_POINTER_PLACER::PlanPower( const SCH_PIN& aTarget, const std::string& aRail,
                                                                     wxString* aWhyNot ) const
{
    const SCH_SHEET_PATH& sheet = m_frame->GetCurrentSheet();
    const LIB_ID          id( wxS( "power" ), wxString::FromUTF8( aRail ) );
    LIB_SYMBOL*           lib = m_frame->GetLibSymbol( id );

    if( !lib )
    {
        if( aWhyNot )
            *aWhyNot = wxString::Format( _( "Power symbol %s could not be loaded." ), id.GetUniStringLibId() );

        return nullptr;
    }

    REFERENCE_ALLOCATOR refs( m_frame );
    auto symbol = std::make_unique<SCH_SYMBOL>( *lib, id, &sheet, 1, 0, aTarget.GetPosition(), &m_frame->Schematic() );
    symbol->SetRef( &sheet, refs.Next( "#PWR", 2 ) );

    auto plan = std::make_unique<PIN_POINTER_PLACEMENT>();
    plan->items.push_back( std::move( symbol ) );
    plan->summary = wxString::Format( wxS( "%s %s %s" ), wxString::FromUTF8( aRail ), _( "on pin" ),
                                      aTarget.GetShownNumber() );
    return plan;
}


bool PIN_POINTER_PLACER::Commit( PIN_POINTER_PLACEMENT& aPlan ) const
{
    SCH_SCREEN* screen = m_frame->GetScreen();

    if( !screen || aPlan.items.empty() )
        return false;

    // One commit for everything: a single Undo removes the part, its wires and its power symbol together.
    SCH_COMMIT commit( m_frame );

    for( SCH_ITEM* item : aPlan.removals )
        commit.Remove( item, screen );

    for( std::unique_ptr<SCH_ITEM>& item : aPlan.items )
        commit.Add( item.release(), screen );

    aPlan.removals.clear();

    aPlan.items.clear();
    commit.Push( _( "Place Pin-Pointer Suggestion" ) );
    return true;
}
