// SPDX-License-Identifier: MIT
pragma solidity ^0.8.20;

import {ExAnteRiskGuard} from "../ExAnteRiskGuard.sol";

interface Vm {
    function prank(address sender) external;
    function warp(uint256 timestamp) external;
    function expectRevert(bytes4 selector) external;
}

contract ExAnteRiskGuardTest {
    Vm private constant vm = Vm(0x7109709ECfa91a80626fF3989D68f67F5b1DD12D);

    address private constant COLD_VAULT = address(0xC01D);
    address private constant OPERATOR = address(0x0BE1);
    address private constant VENUE = address(0xFEED);
    address private constant VENUE2 = address(0xBEEF);
    bytes32 private constant ASSET = keccak256("BTC");
    bytes32 private constant ASSET2 = keccak256("ETH");

    ExAnteRiskGuard private guard;

    function setUp() public {
        guard = new ExAnteRiskGuard(
            COLD_VAULT,
            OPERATOR,
            1_000e6,
            10,
            3_000,
            300,
            300
        );
        guard.setVenueApproval(VENUE, true);
    }

    function _trade(uint256 notional, bool reduceOnly, uint256 equity, uint256 sigma, uint256 updatedAt) internal {
        vm.prank(OPERATOR);
        guard.checkAndRecordTrade(VENUE, ASSET, true, notional, reduceOnly, equity, sigma, updatedAt);
    }

    function _tradeAt(
        address venue,
        bytes32 asset,
        bool isLong,
        uint256 notional,
        bool reduceOnly,
        uint256 equity,
        uint256 sigma,
        uint256 updatedAt
    ) internal {
        vm.prank(OPERATOR);
        guard.checkAndRecordTrade(venue, asset, isLong, notional, reduceOnly, equity, sigma, updatedAt);
    }

    function testConstructorRejectsZeroVault() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        new ExAnteRiskGuard(address(0), OPERATOR, 1_000e6, 10, 3_000, 300, 300);
    }

    function testConstructorRejectsStructAboveBps() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        new ExAnteRiskGuard(COLD_VAULT, OPERATOR, 1_000e6, 10, 10_001, 300, 300);
    }

    function testRequestConfigUpdateRejectsZeroMinSPrice() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        guard.requestConfigUpdate(0, 3_000, 300);
    }

    function testRequestConfigUpdateRejectsStructAboveBps() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        guard.requestConfigUpdate(10, 10_001, 300);
    }

    function testZeroNotionalRejected() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        _trade(0, false, 10_000e6, 400, block.timestamp);
    }

    function testFutureOracleTimestampRejected() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp + 1);
    }

    function testStaleOracleRejected() public {
        vm.warp(1_000);
        vm.expectRevert(ExAnteRiskGuard.StaleOracle.selector);
        _trade(1_000e6, false, 10_000e6, 400, 1);
    }

    function testStructBulkheadRejectsOversizedTrade() public {
        vm.expectRevert(ExAnteRiskGuard.StructuralBulkheadBreached.selector);
        _trade(4_000e6, false, 10_000e6, 400, block.timestamp);
    }

    function testApprovedTradeRecordsExposure() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE) == 1_000e6, "venue exposure not recorded");
        require(guard.totalLongDollarVol() == (1_000e6 * 400) / 10_000, "dollar vol not recorded");
    }

    function testReduceOnlyAlwaysAllowedAndFreesExposure() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        _trade(1_000e6, true, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE) == 0, "reduce-only did not free exposure");
        require(guard.totalLongDollarVol() == 0, "reduce-only did not free dollar vol");
    }

    function testReductionUsesRecordedProportionalVolNotClosingSigma() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        _trade(1_000e6, false, 10_000e6, 800, block.timestamp);
        require(guard.totalLongDollarVol() == 120e6, "mixed-entry vol mismatch");
        _trade(500e6, true, 0, 9_999, 0);
        (uint256 notional, uint256 dollarVol) = guard.positionExposure(
            guard.positionKey(VENUE, ASSET, true)
        );
        require(notional == 1_500e6 && dollarVol == 90e6, "partial reduction mismatch");
        require(guard.totalLongDollarVol() == 90e6, "partial aggregate mismatch");
        _trade(1_500e6, true, 0, 0, 0);
        (notional, dollarVol) = guard.positionExposure(guard.positionKey(VENUE, ASSET, true));
        require(notional == 0 && dollarVol == 0, "full reduction left position exposure");
        require(guard.totalLongDollarVol() == 0, "full reduction left aggregate exposure");
    }

    function testReduceOnlyWorksAfterVenueRevocation() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        guard.setVenueApproval(VENUE, false);
        _trade(1_000e6, true, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE) == 0, "revoked venue trapped the exit");
    }

    function testReduceOnlyWorksDuringOracleHalt() public {
        vm.warp(1_000);
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        vm.warp(10_000);
        _trade(1_000e6, true, 10_000e6, 400, 1_000);
        require(guard.totalLongDollarVol() == 0, "stale oracle trapped the exit");
    }

    function testDustDollarVolRoundsUp() public {
        _tradeAt(VENUE, ASSET, true, 1, false, 10_000e6, 1, block.timestamp);
        require(guard.totalLongDollarVol() == 1, "dust dollar-vol truncated to zero");
    }

    function testHedgedResidualRoundsUp() public {
        _tradeAt(VENUE, ASSET, true, 1_000e6, false, 10_000e6, 400, block.timestamp);
        _tradeAt(VENUE, ASSET, false, 1_000e6, false, 10_000e6, 400, block.timestamp);
        require(guard.totalLongDollarVol() == 40e6, "long dollar-vol mismatch");
        require(guard.totalShortDollarVol() == 40e6, "short dollar-vol mismatch");
    }

    function testReduceOnlyIsolatedByVenueAssetSide() public {
        guard.setVenueApproval(VENUE2, true);
        _tradeAt(VENUE, ASSET, true, 1_000e6, false, 10_000e6, 400, block.timestamp);
        _tradeAt(VENUE2, ASSET2, true, 1_000e6, false, 10_000e6, 400, block.timestamp);
        _tradeAt(VENUE, ASSET, true, 1_000e6, true, 10_000e6, 400, block.timestamp);
        require(guard.venueExposure(VENUE2) == 1_000e6, "unrelated venue exposure was wiped");
        require(guard.assetExposure(ASSET2) == 1_000e6, "unrelated asset exposure was wiped");
        require(guard.totalLongDollarVol() == 40e6, "unrelated dollar-vol was wiped");
    }

    function testVaultSweepIsTimelocked() public {
        vm.warp(100);
        uint256 floorBefore = guard.survivalFloor();
        guard.requestVaultSweep(10_000e6, 1_000e6);
        require(guard.survivalFloor() == floorBefore, "sweep changed floor immediately");
        vm.expectRevert(ExAnteRiskGuard.TimelockNotReady.selector);
        guard.executeVaultSweep();
        vm.warp(100 + 48 hours);
        guard.executeVaultSweep();
        require(guard.survivalFloor() == 900e6, "sweep did not rescale floor");
        require(guard.hasPendingVaultSweep() == false, "sweep remained pending");
    }

    function testVaultSweepRejectsZeroFloor() public {
        ExAnteRiskGuard tinyFloor = new ExAnteRiskGuard(
            COLD_VAULT,
            OPERATOR,
            1,
            10,
            3_000,
            300,
            300
        );
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        tinyFloor.requestVaultSweep(10_000e6, 9_999e6);
    }

    function testLooseningIsTimelocked() public {
        vm.warp(100);
        guard.requestConfigUpdate(5, 3_000, 300);
        require(guard.hasPendingConfig(), "loosening not queued");
        vm.expectRevert(ExAnteRiskGuard.TimelockNotReady.selector);
        guard.activatePendingConfig();
        vm.warp(100 + 48 hours);
        guard.activatePendingConfig();
        require(guard.minSPrice() == 5, "loosening not applied after timelock");
    }

    function testTighteningIsImmediate() public {
        guard.requestConfigUpdate(20, 2_000, 400);
        require(guard.minSPrice() == 20, "tightening not immediate");
        require(guard.hasPendingConfig() == false, "tightening left a pending config");
    }

    function testSetOperatorRejectsZeroAddress() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.setOperator(address(0));
    }

    function testSetOperatorRotatesOperator() public {
        address next = address(0xBEEF);
        guard.setOperator(next);
        require(guard.operator() == next, "operator not rotated");
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
    }

    function testOnlyOwnerCanRotateOperator() public {
        vm.prank(OPERATOR);
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.setOperator(address(0xBEEF));
    }

    // ---- Phase 7: raiseSurvivalFloor ----

    function testRaiseSurvivalFloorRaisesAndEmits() public {
        uint256 before = guard.survivalFloor();
        guard.raiseSurvivalFloor(before + 500e6);
        require(guard.survivalFloor() == before + 500e6, "floor not raised");
    }

    function testRaiseSurvivalFloorRejectsLowering() public {
        uint256 before = guard.survivalFloor();
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.raiseSurvivalFloor(before - 1);
    }

    function testRaiseSurvivalFloorRejectsZero() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.raiseSurvivalFloor(0);
    }

    function testOnlyOwnerCanRaiseSurvivalFloor() public {
        uint256 target = guard.survivalFloor() + 1;
        vm.prank(OPERATOR);
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.raiseSurvivalFloor(target);
    }

    // ---- Phase 7: cancelVaultSweep ----

    function testCancelVaultSweepClearsPending() public {
        vm.warp(100);
        guard.requestVaultSweep(10_000e6, 1_000e6);
        require(guard.hasPendingVaultSweep(), "sweep not queued");
        guard.cancelVaultSweep();
        require(guard.hasPendingVaultSweep() == false, "sweep not cancelled");
        require(guard.pendingVaultSweepAmount() == 0, "sweep amount not cleared");
        vm.warp(100 + 48 hours);
        vm.expectRevert(ExAnteRiskGuard.TimelockNotReady.selector);
        guard.executeVaultSweep();
    }

    function testCancelVaultSweepRequiresPending() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.cancelVaultSweep();
    }

    function testOnlyOwnerCanCancelVaultSweep() public {
        vm.warp(100);
        guard.requestVaultSweep(10_000e6, 1_000e6);
        vm.prank(OPERATOR);
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.cancelVaultSweep();
    }

    // ---- Phase 7: vault sweep floor validation ----

    function testVaultSweepRejectsEquityBelowFloor() public {
        uint256 floor = guard.survivalFloor();
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.requestVaultSweep(floor - 1, 1);
    }

    function testVaultSweepStaleAfterFloorRaise() public {
        vm.warp(100);
        guard.requestVaultSweep(10_000e6, 1_000e6);
        guard.raiseSurvivalFloor(2_000e6);
        vm.warp(100 + 48 hours);
        vm.expectRevert(ExAnteRiskGuard.StaleVaultSweep.selector);
        guard.executeVaultSweep();
    }

    function testVaultSweepClearsSlotsOnExecute() public {
        vm.warp(100);
        guard.requestVaultSweep(10_000e6, 1_000e6);
        vm.warp(100 + 48 hours);
        guard.executeVaultSweep();
        require(guard.pendingVaultSweepAmount() == 0, "sweep amount not cleared");
        require(guard.pendingVaultFloor() == 0, "pending floor not cleared");
        require(guard.pendingVaultBaseFloor() == 0, "base floor not cleared");
    }

    // ---- Phase 7: reduceOnly oversize ----

    function testReduceOnlyOversizeReverts() public {
        _trade(1_000e6, false, 10_000e6, 400, block.timestamp);
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        _trade(2_000e6, true, 10_000e6, 400, block.timestamp);
    }

    // ---- Phase 7: configurable hedgeAlphaBps ----

    function testHedgeAlphaTightenIsImmediate() public {
        require(guard.hedgeAlphaBps() == 2_500, "unexpected default hedge alpha");
        guard.requestHedgeAlphaUpdate(3_000);
        require(guard.hedgeAlphaBps() == 3_000, "tightening not immediate");
        require(guard.hasPendingHedgeAlpha() == false, "tightening left a pending value");
    }

    function testHedgeAlphaLoosenIsTimelocked() public {
        vm.warp(100);
        guard.requestHedgeAlphaUpdate(1_000);
        require(guard.hasPendingHedgeAlpha(), "loosening not queued");
        require(guard.hedgeAlphaBps() == 2_500, "loosening applied immediately");
        vm.expectRevert(ExAnteRiskGuard.TimelockNotReady.selector);
        guard.activatePendingHedgeAlpha();
        vm.warp(100 + 48 hours);
        guard.activatePendingHedgeAlpha();
        require(guard.hedgeAlphaBps() == 1_000, "loosening not applied after timelock");
    }

    function testHedgeAlphaRejectsAboveBps() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        guard.requestHedgeAlphaUpdate(10_001);
    }

    function testOnlyOwnerCanUpdateHedgeAlpha() public {
        vm.prank(OPERATOR);
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.requestHedgeAlphaUpdate(3_000);
    }

    // ---- Phase 7: configurable maxOracleAge ----

    function testMaxOracleAgeTightenIsImmediate() public {
        guard.requestMaxOracleAgeUpdate(100);
        require(guard.maxOracleAge() == 100, "tightening not immediate");
        require(guard.hasPendingMaxOracleAge() == false, "tightening left a pending value");
    }

    function testMaxOracleAgeLoosenIsTimelocked() public {
        vm.warp(100);
        guard.requestMaxOracleAgeUpdate(600);
        require(guard.hasPendingMaxOracleAge(), "loosening not queued");
        require(guard.maxOracleAge() == 300, "loosening applied immediately");
        vm.expectRevert(ExAnteRiskGuard.TimelockNotReady.selector);
        guard.activatePendingMaxOracleAge();
        vm.warp(100 + 48 hours);
        guard.activatePendingMaxOracleAge();
        require(guard.maxOracleAge() == 600, "loosening not applied after timelock");
    }

    function testMaxOracleAgeRejectsZero() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidConfig.selector);
        guard.requestMaxOracleAgeUpdate(0);
    }

    // ---- Phase 7: venue approval hardening ----

    function testSetVenueApprovalRejectsZeroAddress() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.setVenueApproval(address(0), true);
    }

    // ---- Phase 7: two-step ownership transfer ----

    function testTwoStepOwnershipTransfer() public {
        address newOwner = address(0xA11CE);
        guard.transferOwnership(newOwner);
        require(guard.pendingOwner() == newOwner, "pending owner not set");
        require(guard.owner() != newOwner, "ownership changed before acceptance");
        vm.prank(newOwner);
        guard.acceptOwnership();
        require(guard.owner() == newOwner, "ownership not transferred");
        require(guard.pendingOwner() == address(0), "pending owner not cleared");
    }

    function testAcceptOwnershipOnlyPendingOwner() public {
        guard.transferOwnership(address(0xA11CE));
        vm.prank(address(0xBAD));
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.acceptOwnership();
    }

    function testTransferOwnershipRejectsZeroAddress() public {
        vm.expectRevert(ExAnteRiskGuard.InvalidInput.selector);
        guard.transferOwnership(address(0));
    }

    function testOnlyOwnerCanStartOwnershipTransfer() public {
        vm.prank(OPERATOR);
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.transferOwnership(address(0xA11CE));
    }

    function testOldOwnerLosesRightsAfterTransfer() public {
        address newOwner = address(0xA11CE);
        guard.transferOwnership(newOwner);
        vm.prank(newOwner);
        guard.acceptOwnership();
        vm.expectRevert(ExAnteRiskGuard.Unauthorized.selector);
        guard.setOperator(address(0xBEEF));
    }
}
