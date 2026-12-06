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

#include <pin_pointer/pin_pointer_query.h>

#include <advanced_config.h>
#include <connection_graph.h>
#include <connectivity/conn_facade.h>
#include <pin_pointer/engine/pp_normalize.h>
#include <pin_pointer/engine/pp_roles.h>
#include <lib_symbol.h>
#include <sch_pin.h>
#include <sch_screen.h>
#include <sch_sheet_path.h>
#include <sch_symbol.h>
#include <schematic.h>
#include <title_block.h>

#include <wx/log.h>

#include <algorithm>
#include <map>
#include <memory>
#include <regex>
#include <set>
#include <unordered_map>


namespace
{
std::string toUtf8( const wxString& aText )
{
    return std::string( aText.utf8_str() );
}


/// Net names that are power rails by name alone (same patterns as the offline parser).
bool isRailName( const std::string& aName )
{
    static const std::regex rail( "^\\+?3\\.?3V?$|^3V3$|^\\+3V3$|^\\+?5V?$|^5V$|^\\+5V$|^GND$|^DGND$|^AGND$|^VSS$"
                                  "|^\\+?12V$|^VBAT$|^V_BAT$|^VCC$|^VDD$|^VBUS$",
                                  std::regex::icase | std::regex::optimize );
    return std::regex_match( aName, rail );
}


/// One net of the live schematic: its name, whether it is a rail and every pin on it (across sheets).
struct NET_INFO
{
    std::string                                           name;
    bool                                                  isPowerRail = false;
    bool                                                  nameIsAuto = false;
    std::vector<std::pair<const SCH_PIN*, const SCH_SHEET_PATH*>> pins;
};


bool isPowerSymbol( const SCH_PIN* aPin )
{
    const SCH_SYMBOL* symbol = dynamic_cast<const SCH_SYMBOL*>( aPin->GetParentSymbol() );
    return symbol && symbol->IsPower();
}


/// Resolves nets and part facts for one query; caches nets so each is computed once.
class NET_RESOLVER
{
public:
    explicit NET_RESOLVER( SCHEMATIC& aSchematic ) : m_schematic( aSchematic ) {}

    const NET_INFO* Net( SCH_PIN* aPin, const SCH_SHEET_PATH& aSheet )
    {
        if( ADVANCED_CFG::GetCfg().m_ConnectivityEngine )
            return netFromFacade( aPin, aSheet );

        return netFromGraph( aPin, aSheet );
    }

private:
    /// KiCad 11's connectivity engine (the default): pins resolve through SCHEMATIC::Connectivity().
    const NET_INFO* netFromFacade( SCH_PIN* aPin, const SCH_SHEET_PATH& aSheet )
    {
        std::optional<SCH_CONNECTIVITY::NET_VIEW> view =
                m_schematic.Connectivity().GetSubgraphForItem( aPin->m_Uuid, aSheet.PathRef() );

        if( !view )
        {
            wxLogTrace( wxT( "KICAD_PIN_POINTER" ), wxS( "no net for pin %s of %s on sheet %s" ), aPin->GetNumber(),
                        aPin->GetParentSymbol() ? aPin->GetParentSymbol()->GetRef( &aSheet ) : wxString(),
                        aSheet.PathAsString() );
            return nullptr;
        }

        const wxString name = view->Name();
        auto           it = m_cache.find( name );

        if( it != m_cache.end() )
            return &it->second;

        NET_INFO info;
        info.name = toUtf8( name );

        const SCH_ITEM* driver = view->Driver();
        info.nameIsAuto = driver && driver->Type() == SCH_PIN_T && !isPowerSymbol( static_cast<const SCH_PIN*>( driver ) );

        // The same net can span sheets through global and hierarchical labels: gather every instance.
        std::vector<SCH_CONNECTIVITY::NET_VIEW> instances;

        if( std::optional<SCH_CONNECTIVITY::NET_GROUP> group = m_schematic.Connectivity().NetByName( name ) )
            instances = group->instances;

        if( instances.empty() )
            instances.push_back( *view );

        for( const SCH_CONNECTIVITY::NET_VIEW& instance : instances )
        {
            std::optional<SCH_SHEET_PATH> sheet = m_schematic.Hierarchy().GetSheetPathByKIIDPath( instance.Instance() );

            if( !sheet )
                continue;

            m_sheets.push_back( std::make_unique<SCH_SHEET_PATH>( *sheet ) );
            const SCH_SHEET_PATH* sheetPtr = m_sheets.back().get();

            for( SCH_ITEM* item : instance.Items() )
            {
                if( item->Type() != SCH_PIN_T )
                    continue;

                const SCH_PIN* pin = static_cast<const SCH_PIN*>( item );
                info.pins.emplace_back( pin, sheetPtr );

                if( isPowerSymbol( pin ) )
                    info.isPowerRail = true;
            }
        }

        if( isRailName( info.name ) )
            info.isPowerRail = true;

        return &m_cache.emplace( name, std::move( info ) ).first->second;
    }

    /// The pre-11 connection graph, used when the legacy engine is selected in the advanced settings.
    const NET_INFO* netFromGraph( SCH_PIN* aPin, const SCH_SHEET_PATH& aSheet )
    {
        CONNECTION_GRAPH* graph = m_schematic.ConnectionGraph();
        CONNECTION_SUBGRAPH* subgraph = graph ? graph->GetSubgraphForItemOnSheet( aPin, aSheet ) : nullptr;

        if( !subgraph )
            return nullptr;

        wxString netName = subgraph->GetNetName();
        auto     it = m_cache.find( netName );

        if( it != m_cache.end() )
            return &it->second;

        NET_INFO info;
        info.name = toUtf8( netName );

        const SCH_ITEM* driver = subgraph->GetDriver();
        info.nameIsAuto = driver && driver->Type() == SCH_PIN_T && !isPowerSymbol( static_cast<const SCH_PIN*>( driver ) );

        for( CONNECTION_SUBGRAPH* sub : graph->GetAllSubgraphs( netName ) )
        {
            for( SCH_ITEM* item : sub->GetItems() )
            {
                if( item->Type() != SCH_PIN_T )
                    continue;

                const SCH_PIN* pin = static_cast<const SCH_PIN*>( item );
                info.pins.emplace_back( pin, &sub->GetSheet() );

                if( isPowerSymbol( pin ) )
                    info.isPowerRail = true;
            }
        }

        if( isRailName( info.name ) )
            info.isPowerRail = true;

        return &m_cache.emplace( netName, std::move( info ) ).first->second;
    }

    SCHEMATIC&                                    m_schematic;
    std::unordered_map<wxString, NET_INFO>        m_cache;
    std::vector<std::unique_ptr<SCH_SHEET_PATH>>  m_sheets;   ///< owns the sheet paths NET_INFO points at
};


struct PART_FACTS
{
    std::string ref;
    std::string libId;
    std::string value;
    std::string keywords;
    std::string family;
    std::string partKey;
};


PART_FACTS partFacts( const SCH_SYMBOL& aSymbol, const SCH_SHEET_PATH& aSheet )
{
    PART_FACTS facts;
    facts.ref = toUtf8( aSymbol.GetRef( &aSheet ) );
    facts.libId = toUtf8( aSymbol.GetLibId().Format() );
    facts.value = toUtf8( aSymbol.GetValue( &aSheet, RESOLVED ) );

    if( aSymbol.GetLibSymbolRef() )
        facts.keywords = toUtf8( aSymbol.GetLibSymbolRef()->GetKeyWords() );

    facts.family = PP_NORMALIZE::DetectFamily( facts.ref, facts.libId, facts.value, facts.keywords );
    facts.partKey = PP_NORMALIZE::NormalizePartKey( facts.libId, facts.value );
    return facts;
}


/// Components already on the net of @a aPin, as (label, role, family) in the engine's vocabulary.
std::vector<PP_ATTACHMENT> attachmentsOnNet( NET_RESOLVER& aNets, SCH_PIN* aPin, const SCH_SHEET_PATH& aSheet )
{
    std::vector<PP_ATTACHMENT> result;
    const NET_INFO*            net = aNets.Net( aPin, aSheet );

    if( !net )
        return result;

    const SCH_SYMBOL* chip = dynamic_cast<const SCH_SYMBOL*>( aPin->GetParentSymbol() );

    // Group the other parts' pins on this net by part, keeping first-seen order.
    std::vector<const SCH_SYMBOL*>                                        order;
    std::map<const SCH_SYMBOL*, std::pair<const SCH_PIN*, const SCH_SHEET_PATH*>> first;

    for( const auto& [pin, sheet] : net->pins )
    {
        const SCH_SYMBOL* symbol = dynamic_cast<const SCH_SYMBOL*>( pin->GetParentSymbol() );

        if( !symbol || symbol == chip || symbol->IsPower() || first.count( symbol ) )
            continue;

        first[symbol] = { pin, sheet };
        order.push_back( symbol );
    }

    for( const SCH_SYMBOL* symbol : order )
    {
        const auto& [opin, osheet] = first[symbol];
        PART_FACTS  facts = partFacts( *symbol, *osheet );

        if( PP_NORMALIZE::IsStoplist( facts.ref, facts.family, facts.value, facts.keywords ) )
            continue;

        // The nets touched by the component's other pins decide whether it is a pull-up, bypass, series part ...
        std::vector<PP_OTHER_NET> otherNets;

        for( SCH_PIN* other : const_cast<SCH_SYMBOL*>( symbol )->GetPins( osheet ) )
        {
            if( other == opin )
                continue;

            if( const NET_INFO* onet = aNets.Net( other, *osheet ) )
                otherNets.push_back( { onet->name, onet->isPowerRail, onet->nameIsAuto } );
        }

        std::string role = PP_ROLES::InferRole( facts.family, facts.ref, facts.value, otherNets,
                                                static_cast<int>( net->pins.size() ) );
        std::string bucket = PP_NORMALIZE::GetValueBucket( facts.value, facts.family );
        std::string label = PP_ROLES::LabelFull( facts.family, facts.partKey, role, bucket );

        // Same decomposition the offline pipeline applies to a label (family:role[:bucket]).
        PP_ATTACHMENT att;
        att.label = label;
        att.ref = facts.ref;
        size_t first = label.find( ':' );

        if( first == std::string::npos )
        {
            att.family = label;
        }
        else
        {
            size_t second = label.find( ':', first + 1 );
            att.family = label.substr( 0, first );
            att.role = label.substr( first + 1, second == std::string::npos ? std::string::npos : second - first - 1 );
        }

        result.push_back( std::move( att ) );
    }

    return result;
}
} // namespace


PIN_POINTER_QUERY_BUILDER::PIN_POINTER_QUERY_BUILDER( SCHEMATIC& aSchematic, const PP_ANCHORS& aAnchors,
                                                      const wxString& aFileName ) :
        m_schematic( aSchematic ),
        m_anchors( aAnchors ),
        m_fileName( aFileName )
{
}


void PIN_POINTER_QUERY_BUILDER::Invalidate()
{
    m_chips.clear();
    m_board.clear();
    m_boardValid = false;
}


PIN_POINTER_QUERY_BUILDER::CHIP_CONTEXT PIN_POINTER_QUERY_BUILDER::buildChipContext(
        const SCH_SYMBOL& aChip, const std::string& aChipKey, const SCH_SHEET_PATH& aSheet ) const
{
    CHIP_CONTEXT ctx;
    NET_RESOLVER nets( m_schematic );

    // A multi-unit chip is several symbols with one reference: collect the pins of every unit on this sheet.
    std::vector<SCH_PIN*> chipPins;

    if( const SCH_SCREEN* screen = aSheet.LastScreen() )
    {
        for( SCH_ITEM* item : screen->Items().OfType( SCH_SYMBOL_T ) )
        {
            SCH_SYMBOL* unit = static_cast<SCH_SYMBOL*>( item );

            if( unit != &aChip && unit->GetRef( &aSheet ) != aChip.GetRef( &aSheet ) )
                continue;

            for( SCH_PIN* pin : unit->GetPins( &aSheet ) )
                chipPins.push_back( pin );
        }
    }

    if( chipPins.empty() )
        chipPins = const_cast<SCH_SYMBOL&>( aChip ).GetPins( &aSheet );

    // Everything already attached to every pin of this chip, keyed by canonical pin (omission detection).
    for( SCH_PIN* pin : chipPins )
    {
        std::vector<PP_ATTACHMENT> atts = attachmentsOnNet( nets, pin, aSheet );

        if( !atts.empty() )
        {
            std::string key = m_anchors.CanonicalizePin( aChipKey, toUtf8( pin->GetName() ), toUtf8( pin->GetNumber() ) );
            auto        it = std::find_if( ctx.byPin.begin(), ctx.byPin.end(),
                                           [&]( const auto& e ) { return e.first == key; } );

            if( it == ctx.byPin.end() )
                it = ctx.byPin.insert( ctx.byPin.end(), { key, {} } );

            for( const PP_ATTACHMENT& att : atts )
                it->second.push_back( att.label );
        }

        // Cross-pin context: every part on any pin of the chip, once, with the pins it touches and their first function.
        {
            const std::string key = m_anchors.CanonicalizePin( aChipKey, toUtf8( pin->GetName() ), toUtf8( pin->GetNumber() ) );
            const std::vector<std::string> funcs = m_anchors.GetPinFunctions( aChipKey, key );

            for( const PP_ATTACHMENT& att : atts )
            {
                auto part = std::find_if( ctx.parts.begin(), ctx.parts.end(),
                                          [&]( const auto& e ) { return e.first == att.ref; } );

                if( part == ctx.parts.end() )
                {
                    ctx.parts.push_back( { att.ref, PP_CHIP_PART() } );
                    part = ctx.parts.end() - 1;
                    part->second.label = att.label;
                }

                PP_CHIP_PART& cp = part->second;

                if( std::find( cp.pins.begin(), cp.pins.end(), key ) == cp.pins.end() )
                    cp.pins.push_back( key );

                if( !funcs.empty() && std::find( cp.funcs.begin(), cp.funcs.end(), funcs.front() ) == cp.funcs.end() )
                    cp.funcs.push_back( funcs.front() );
            }
        }

        ctx.pinAttachments.emplace( pin, std::move( atts ) );
    }

    return ctx;
}


std::optional<PP_QUERY> PIN_POINTER_QUERY_BUILDER::Build( const SCH_PIN& aPin, const SCH_SHEET_PATH& aSheet ) const
{
    const SCH_SYMBOL* chip = dynamic_cast<const SCH_SYMBOL*>( aPin.GetParentSymbol() );

    if( !chip || chip->IsPower() )
        return std::nullopt;

    PART_FACTS chipFacts = partFacts( *chip, aSheet );
    std::optional<std::string> chipKey = m_anchors.ResolveChip( chipFacts.libId, chipFacts.value, chipFacts.ref );

    if( !chipKey )
        return std::nullopt;

    PP_QUERY query;
    query.chipRef = chipFacts.ref;
    query.chipKey = *chipKey;
    query.chipFamily = m_anchors.GetFamily( *chipKey );
    query.pinKey = m_anchors.CanonicalizePin( *chipKey, toUtf8( aPin.GetName() ), toUtf8( aPin.GetNumber() ) );
    query.pinFunctions = m_anchors.GetPinFunctions( *chipKey, query.pinKey );
    query.fileName = toUtf8( m_fileName );

    const std::string ctxKey = chipFacts.ref + "@" + toUtf8( aSheet.PathAsString() );
    auto              ctx = m_chips.find( ctxKey );

    if( ctx == m_chips.end() )
        ctx = m_chips.emplace( ctxKey, buildChipContext( *chip, *chipKey, aSheet ) ).first;

    auto pinAtts = ctx->second.pinAttachments.find( &aPin );

    if( pinAtts != ctx->second.pinAttachments.end() )
    {
        query.netAttachments = pinAtts->second;
    }
    else
    {
        NET_RESOLVER nets( m_schematic );
        query.netAttachments = attachmentsOnNet( nets, const_cast<SCH_PIN*>( &aPin ), aSheet );
    }

    query.attachmentsByPin = ctx->second.byPin;

    for( const auto& [ref, part] : ctx->second.parts )
        query.chipParts.push_back( part );

    // Board summary: every placed non-power part that is not a test point, hole, flag ...
    if( !m_boardValid )
    {
        m_board.clear();

        for( const SCH_SHEET_PATH& sheet : m_schematic.BuildUnorderedSheetList() )
        {
            if( !sheet.LastScreen() )
                continue;

            for( SCH_ITEM* item : sheet.LastScreen()->Items().OfType( SCH_SYMBOL_T ) )
            {
                const SCH_SYMBOL* symbol = static_cast<const SCH_SYMBOL*>( item );

                if( symbol->IsPower() )
                    continue;

                PART_FACTS facts = partFacts( *symbol, sheet );

                if( PP_NORMALIZE::IsStoplist( facts.ref, facts.family, facts.value, facts.keywords ) )
                    continue;

                m_board.push_back( { facts.family, facts.value, facts.libId } );
            }
        }

        m_boardValid = true;
    }

    query.boardParts = m_board;

    // Hints: only the file name and title are used by the shipped model.
    query.hints.push_back( { "filename", query.fileName } );

    if( const SCH_SCREEN* screen = aSheet.LastScreen() )
    {
        const wxString& title = screen->GetTitleBlock().GetTitle();

        if( !title.IsEmpty() )
            query.hints.push_back( { "title", toUtf8( title ) } );
    }

    return query;
}
