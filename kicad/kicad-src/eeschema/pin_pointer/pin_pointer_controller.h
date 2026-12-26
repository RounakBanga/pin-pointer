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

#ifndef PIN_POINTER_CONTROLLER_H
#define PIN_POINTER_CONTROLLER_H

#include <pin_pointer/engine/pp_engine.h>
#include <pin_pointer/engine/pp_model.h>

#include <kiid.h>
#include <math/vector2d.h>

#include <wx/event.h>
#include <wx/string.h>
#include <wx/timer.h>

#include <memory>

class SCH_EDIT_FRAME;
class PANEL_PIN_POINTER;
class SCH_COLLECTOR;
class SCH_PIN;
class SCH_SYMBOL;
class PIN_POINTER_QUERY_BUILDER;
struct PIN_POINTER_PLACEMENT;

/**
 * Owns the Pin-Pointer feature state for one schematic editor frame: the on/off switch (persisted in the
 * Eeschema settings), the lazily loaded model and engine, and the link to the dock panel.
 *
 * The model is loaded the first time it is needed, never at startup, so the feature costs nothing when unused.
 */
class PIN_POINTER_CONTROLLER : public wxEvtHandler
{
public:
    PIN_POINTER_CONTROLLER( SCH_EDIT_FRAME* aFrame, PANEL_PIN_POINTER* aPanel );
    ~PIN_POINTER_CONTROLLER();

    bool IsEnabled() const { return m_enabled; }

    /// Turn suggestions on or off; persists the choice and updates the panel and toolbar.
    void SetEnabled( bool aEnabled );

    /// Load the model if needed. Returns false (and shows why in the panel) when it is unavailable.
    bool EnsureModel();

    /**
     * Called by the selection tool on every mouse motion while Pin-Pointer is on.
     *
     * @param aCollector items under the cursor, or nullptr when there are none.
     * @param aPos       cursor position in schematic coordinates, used to pick the nearest pin.
     */
    void OnMotion( const SCH_COLLECTOR* aCollector, const VECTOR2I& aPos );

    /// The schematic changed: drop what was derived from it so the next hover reads the new state.
    void Invalidate();

    /**
     * Show suggestion @a aIndex (0-2) of the last hovered pin as a ghost on the canvas.  Nothing is added to the
     * schematic.
     */
    void PreviewSuggestion( int aIndex );

    /**
     * Place suggestion @a aIndex (0-2) of the last hovered pin: the part, its wires and any power symbol are added
     * as ONE undoable step.
     *
     * @return true when something was placed.
     */
    bool AcceptSuggestion( int aIndex );

    /**
     * Add every part and power symbol the hovered chip cannot do without and does not have yet, as one undoable
     * step (knowledge/chips: values from each manufacturer's own reference circuit).
     *
     * @return the number of parts and symbols added.
     */
    int AddEssentials();

    /// Remove the ghost and forget the pin the suggestions were for (Escape).
    void Dismiss();

    /// Null until EnsureModel() succeeded.
    const PP_ENGINE* Engine() const { return m_engine.get(); }
    const PP_MODEL*  Model() const { return m_model.get(); }

    /// Where the model file is looked for: KICAD_PINPOINTER_MODEL, then the stock data directory.
    static wxString FindModelPath();

private:
    void onEnableEvent( wxCommandEvent& aEvent );

    /// Build the query for a hovered pin from the live schematic and show the engine's answer.
    void suggestFor( const SCH_PIN& aPin, bool aShowGhost = true );

    /// Rebuild KiCad's connection index if it does not know @a aPin (seen right after opening an older file).
    void ensureConnectivity( const SCH_PIN& aPin );

    /// The missing essentials of one chip, each with the number of the pin it goes on.
    std::vector<std::pair<PP_NEED, wxString>> missingEssentials( SCH_SYMBOL& aChip );

    /// Tell the panel how many essentials the chip of the hovered pin still lacks.
    void showEssentials( SCH_SYMBOL& aChip );

    void onEssentialsEvent( wxCommandEvent& aEvent );

    /// Fold the last @a aCount undo steps into one.
    void mergeUndoSteps( int aCount );
    void onAcceptEvent( wxCommandEvent& aEvent );
    void onPreviewEvent( wxCommandEvent& aEvent );

    /// The pin the panel currently shows suggestions for, or nullptr when the schematic changed under it.
    SCH_PIN* targetPin() const;

    void clearGhost( bool aRefresh = true );

    /// Diagnostics: with KICAD_PINPOINTER_DUMP=<file> set, the facts and suggestions for every anchor-chip pin of the
    /// loaded sheet are appended to <file> as one JSON line per pin, then the editor closes.  Used by the sweeps
    /// that compare KiCad's connectivity with the Python reference over thousands of real schematics.
    void startDumpIfRequested();
    void onDumpTimer( wxTimerEvent& aEvent );
    void runDump();

    SCH_EDIT_FRAME*    m_frame;
    PANEL_PIN_POINTER* m_panel;
    bool               m_enabled;
    bool               m_modelTried;
    KIID               m_hoverPin;    ///< Pin currently shown in the panel, niluuid if none

    std::unique_ptr<PP_MODEL>  m_model;
    std::unique_ptr<PP_ENGINE> m_engine;

    std::unique_ptr<PIN_POINTER_QUERY_BUILDER> m_builder;   ///< keeps per-chip facts between hovers
    wxString                                   m_builderFile;

    PP_RESULT m_lastResult;            ///< what the panel shows; the suggestions the keys and rows act on
    KIID      m_targetSymbol;          ///< the chip of the last hovered pin (the pin itself is found again by number)
    wxString  m_targetPinNumber;
    const void* m_rebuiltScreen = nullptr;   ///< sheet whose connection index was already rebuilt
    std::unique_ptr<PIN_POINTER_PLACEMENT> m_ghost;   ///< preview currently on the canvas

    std::unique_ptr<wxTimer> m_dumpTimer;   ///< only exists in dump mode
    wxString                 m_dumpPath;
    int                      m_dumpTicks = 0;
    bool                     m_dumpSheetSeen = false;
};

#endif // PIN_POINTER_CONTROLLER_H
